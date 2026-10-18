"""OpenMDAO driver adapter; candidate evaluation is supplied by the application."""

import itertools
import math
from collections.abc import Callable, Sequence
from typing import Any

from design_engine.optimization_contracts import (
    ContinuousVariable,
    FFDVariable,
    OptimizationCommon,
    SweepVariable,
)


class OptimizationFailure(Exception):
    """The selected OpenMDAO route could not produce an optimization result."""


class OptimizationCancelled(Exception):
    """The owning optimization job was cancelled or superseded."""


CandidateEvaluator = Callable[[dict[str, float]], dict[str, Any]]
DriverVariable = SweepVariable | ContinuousVariable | FFDVariable


def _openmdao() -> Any:
    try:
        import openmdao.api as om  # type: ignore[import-untyped]
    except ImportError as exc:
        raise OptimizationFailure("OpenMDAO is unavailable in the optimization worker") from exc
    return om


def versions() -> dict[str, str]:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return {name: version(name) for name in ("openmdao", "scipy")}
    except PackageNotFoundError as exc:
        raise OptimizationFailure(f"Optimization dependency is unavailable: {exc}") from exc


def _run_problem(
    arguments: OptimizationCommon,
    variables: Sequence[DriverVariable],
    evaluator: CandidateEvaluator,
    *,
    mode: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    om = _openmdao()
    names = [variable.name for variable in variables]
    response_names = list(
        dict.fromkeys(
            [arguments.objective.quantity, *(item.quantity for item in arguments.constraints)]
        )
    )
    response_indices = {name: index for index, name in enumerate(response_names)}
    candidate_rows: list[dict[str, Any]] = []
    failed_objective = 1e30
    cache: dict[tuple[float, ...], dict[str, Any]] = {}
    budget_exhausted = False

    def evaluate_candidate(values: dict[str, float]) -> dict[str, Any]:
        nonlocal budget_exhausted
        identity = tuple(values[name] for name in names)
        if mode == "adjoint" and identity in cache:
            return cache[identity]
        if mode == "adjoint" and len(candidate_rows) >= arguments.max_evaluations:
            budget_exhausted = True
            raise OptimizationFailure("Adjoint evaluation budget exhausted")
        try:
            candidate = evaluator(values)
        except OptimizationCancelled:
            raise
        except Exception as exc:
            candidate = {"status": "failed", "error": str(exc), "values": values}
        candidate_rows.append(candidate)
        cache[identity] = candidate
        return candidate

    objective_scale = 1.0
    if mode == "adjoint":
        initial_values = {
            variable.name: variable.initial_m
            for variable in variables
            if isinstance(variable, FFDVariable)
        }
        seed = evaluate_candidate(initial_values)
        seed_value = seed.get("quantities", {}).get(arguments.objective.quantity, {}).get("value")
        if isinstance(seed_value, (int, float)) and math.isfinite(seed_value) and seed_value != 0:
            objective_scale = abs(float(seed_value))

    class EvaluationComponent(om.ExplicitComponent):  # type: ignore[misc, name-defined]
        def setup(self) -> None:
            self.declare_partials(of="*", wrt="*", method="exact" if mode == "adjoint" else "fd")
            for index, _variable in enumerate(variables):
                self.add_input(f"x_{index}", val=0.0)
            self.add_output("driver_objective", val=failed_objective)
            self.add_output("evidence_gate", val=0.0)
            for index in range(len(response_names)):
                self.add_output(f"response_{index}", val=0.0)
            self.latest_candidate: dict[str, Any] = {}

        def compute(self, inputs: Any, outputs: Any) -> None:
            values = {name: float(inputs[f"x_{index}"][0]) for index, name in enumerate(names)}
            candidate = evaluate_candidate(values)
            self.latest_candidate = candidate
            metrics = candidate.get("quantities", {})
            objective = metrics.get(arguments.objective.quantity, {}).get("value")
            if not isinstance(objective, (int, float)) or not math.isfinite(objective):
                outputs["driver_objective"] = failed_objective
                outputs["evidence_gate"] = 0.0
            else:
                outputs["driver_objective"] = (
                    -float(objective)
                    if arguments.objective.direction == "maximize"
                    else float(objective)
                )
                outputs["evidence_gate"] = 1.0 if candidate.get("adequacy") == "pass" else 0.0
            for quantity, index in response_indices.items():
                value = metrics.get(quantity, {}).get("value", 0.0)
                outputs[f"response_{index}"] = (
                    float(value)
                    if isinstance(value, (int, float)) and math.isfinite(value)
                    else 0.0
                )

        def compute_partials(self, _inputs: Any, partials: Any) -> None:
            if mode != "adjoint":
                return
            candidate = self.latest_candidate
            if candidate.get("status") != "succeeded":
                detail = candidate.get("error", "SU2 did not return an adjoint result")
                raise OptimizationFailure(
                    "SU2 candidate failed; OpenMDAO cannot continue without its adjoint gradient: "
                    f"{detail}"
                )
            gradients = candidate.get("gradients", {})
            objective_gradient = gradients.get(arguments.objective.quantity, {})
            sign = -1.0 if arguments.objective.direction == "maximize" else 1.0
            for index, variable in enumerate(variables):
                derivative = objective_gradient.get(variable.name)
                if not isinstance(derivative, (int, float)) or not math.isfinite(derivative):
                    raise OptimizationFailure(
                        f"SU2 did not return a finite gradient for {variable.name!r}"
                    )
                partials["driver_objective", f"x_{index}"] = sign * float(derivative)
                partials["evidence_gate", f"x_{index}"] = 0.0
                for quantity, response_slot in response_indices.items():
                    response_gradient = gradients.get(quantity, {})
                    response_derivative = response_gradient.get(variable.name)
                    if not isinstance(response_derivative, (int, float)) or not math.isfinite(
                        response_derivative
                    ):
                        raise OptimizationFailure(
                            f"SU2 did not return a finite {quantity} gradient for {variable.name!r}"
                        )
                    partials[f"response_{response_slot}", f"x_{index}"] = float(response_derivative)

    problem = om.Problem(reports=False)
    problem.model.add_subsystem("evaluation", EvaluationComponent(), promotes=["*"])
    for index, variable in enumerate(variables):
        if isinstance(variable, SweepVariable):
            lower, upper = min(variable.values), max(variable.values)
        elif isinstance(variable, FFDVariable):
            lower, upper = variable.lower_m, variable.upper_m
        else:
            lower, upper = variable.lower, variable.upper
        problem.model.add_design_var(
            f"x_{index}",
            lower=lower,
            upper=upper,
            ref0=lower,
            ref=upper,
        )
    problem.model.add_objective("driver_objective", ref=objective_scale)
    if mode != "adjoint":
        problem.model.add_constraint("evidence_gate", lower=1.0)
    for constraint in arguments.constraints:
        index = response_indices[constraint.quantity]
        limits: dict[str, float] = {}
        if constraint.minimum is not None:
            limits["lower"] = constraint.minimum
        if constraint.maximum is not None:
            limits["upper"] = constraint.maximum
        problem.model.add_constraint(f"response_{index}", **limits)

    if mode == "sweep":
        sweep_variables = [
            variable for variable in variables if isinstance(variable, SweepVariable)
        ]
        if len(sweep_variables) != len(variables):
            raise OptimizationFailure("Sweep mode requires explicit candidate values")
        cases = [
            [(f"x_{index}", [value]) for index, value in enumerate(case)]
            for case in itertools.product(*(variable.values for variable in sweep_variables))
        ]
        problem.driver = om.DOEDriver(cases)
        expected_evaluations = len(cases)
    elif mode == "adjoint":
        problem.driver = om.ScipyOptimizeDriver(optimizer="SLSQP", disp=False)
        problem.driver.opt_settings["maxiter"] = arguments.max_evaluations - 1
        problem.driver.opt_settings["ftol"] = 1e-8
        expected_evaluations = arguments.max_evaluations
    else:
        problem.driver = om.ScipyOptimizeDriver(optimizer="COBYLA", disp=False)
        problem.driver.opt_settings["maxiter"] = arguments.max_evaluations - 1
        problem.driver.opt_settings["tol"] = 0.01
        expected_evaluations = arguments.max_evaluations

    try:
        problem.setup()
        if mode != "sweep":
            for index, variable in enumerate(variables):
                initial = (
                    variable.initial_m
                    if isinstance(variable, FFDVariable)
                    else variable.initial
                    if isinstance(variable, ContinuousVariable)
                    else None
                )
                if initial is None:
                    raise OptimizationFailure("Sweep variables cannot seed a continuous driver")
                problem.set_val(f"x_{index}", initial)
        driver_result = problem.run_driver()
        driver_failed = not driver_result.success
        driver = {
            "name": "OpenMDAO DOEDriver/ListGenerator"
            if mode == "sweep"
            else "OpenMDAO ScipyOptimizeDriver/SLSQP with SU2 discrete adjoint gradients"
            if mode == "adjoint"
            else "OpenMDAO ScipyOptimizeDriver/COBYLA",
            "status": "completed_with_failure" if driver_failed else "completed",
            "termination_status": str(driver_result.exit_status),
            "evaluation_budget": arguments.max_evaluations,
            "expected_evaluations": expected_evaluations,
            "evaluations": len(candidate_rows),
            **({"design_range_tolerance": 0.01} if mode == "minimize" else {}),
        }
    except OptimizationCancelled:
        raise
    except Exception as exc:
        if mode != "adjoint" or not candidate_rows:
            raise OptimizationFailure(f"OpenMDAO {mode} execution failed: {exc}") from exc
        driver = {
            "name": "OpenMDAO ScipyOptimizeDriver/SLSQP with SU2 discrete adjoint gradients",
            "status": "completed_with_failure",
            "termination_status": "evaluation_budget_exhausted" if budget_exhausted else "failed",
            "error": str(exc),
            "evaluation_budget": arguments.max_evaluations,
            "expected_evaluations": arguments.max_evaluations,
            "evaluations": len(candidate_rows),
        }
    finally:
        problem.cleanup()
    return candidate_rows, driver

"""Independent acceptance expectations for numerical verification decisions and ownership."""

import json

import pytest
from pydantic import ValidationError

from design_engine.adapters import analysis
from design_engine.analysis_contracts import AnalysisVerification, StructuralArguments
from design_engine.analysis_verification import (
    assess_refinement,
    assess_solution,
    assess_temporal_refinement,
)


def verification(sizes=None):
    return AnalysisVerification.model_validate(
        {
            "mesh_sizes_mm": sizes,
            "quantities": [
                {
                    "name": "tip",
                    "field": "DISP",
                    "unit": "m",
                    "absolute_tolerance": 1e-8,
                    "relative_tolerance": 0.02,
                }
            ],
        }
    ).model_dump(mode="json")


def report(value=0.001, count=100):
    return {
        "execution": "succeeded",
        "runtime_identity": "same-source-and-runtime",
        "mesh": {"element_count": count},
        "mesh_adequacy": "not_evaluated",
        "convergence": "converged",
        "conservation": {"status": "pass"},
        "quantities": {
            "tip": {
                "value": value,
                "definition": {
                    "name": "tip",
                    "field": "DISP",
                    "component": 0,
                    "reduction": "maximum",
                    "time_reduction": "final",
                    "unit": "m",
                    "relative_tolerance": 0.02,
                    "absolute_tolerance": 1e-8,
                    "minimum": None,
                    "maximum": None,
                },
            }
        },
    }


def test_stability_needs_two_successive_comparisons_and_genuine_refinement():
    settings = verification()
    runs = [report(0.001, 100), report(0.00101, 200), report(0.001015, 400)]
    assert assess_refinement(runs, settings)["status"] == "pass"
    assert assess_refinement(runs[1:], settings)["status"] == "fail"
    # A stable finest pair cannot hide a still-changing previous pair.
    runs[0]["quantities"]["tip"]["value"] = 0.002
    assert assess_refinement(runs, settings)["status"] == "fail"
    runs[0] = report(0.001, 200)
    assert assess_refinement(runs, settings)["status"] == "fail"


def test_zero_quantities_and_explicit_absolute_tolerance():
    settings = verification()
    result = assess_refinement([report(0, 100), report(0, 200), report(0, 400)], settings)
    assert result["status"] == "pass"
    assert result["comparisons"][0]["quantities"]["tip"]["relative_change"] == 0
    assert (
        assess_refinement([report(0, 100), report(1e-9, 200), report(0, 400)], settings)["status"]
        == "pass"
    )


@pytest.mark.parametrize("failed_check", ["convergence", "conservation"])
def test_stable_fields_cannot_hide_unconverged_or_unbalanced_solutions(failed_check):
    runs = [report(count=100), report(count=200), report(count=400)]
    if failed_check == "convergence":
        runs[0]["convergence"] = "not_converged"
    else:
        runs[0]["conservation"]["status"] = "fail"
    assert assess_refinement(runs, verification())["status"] == "fail"


def test_single_mesh_and_transient_completion_cannot_imply_adequacy():
    single = report()
    assess_solution(single)
    assert single["solution_adequacy"] == "not_evaluated"
    single["mesh_adequacy"] = "pass"
    assess_solution(single)
    assert single["solution_adequacy"] == "pass"
    single.update(
        flow_regime="transient",
        convergence="time_domain_completed",
        residual_convergence="converged",
    )
    assess_solution(single)
    assert single["solution_adequacy"] == "not_evaluated"
    single["residual_convergence"] = "not_converged"
    assess_solution(single)
    assert single["solution_adequacy"] == "fail"
    single["residual_convergence"] = "converged"
    single["mesh_adequacy"] = "pass"
    single["temporal_adequacy"] = "pass"
    assess_solution(single)
    assert single["solution_adequacy"] == "pass"


@pytest.mark.parametrize(
    ("wall_status", "expected"),
    [("pass", "pass"), ("fail", "fail"), ("not_evaluated", "not_evaluated")],
)
def test_turbulent_solution_adequacy_requires_native_wall_resolution(wall_status, expected):
    single = report()
    single.update(
        mesh_adequacy="pass",
        turbulence_model="SST",
        wall_resolution={"status": wall_status},
    )
    assess_solution(single)
    assert single["solution_adequacy"] == expected


def temporal_report(value=1.0, factor=1, *, duration=0.004, mesh="same-mesh"):
    result = report(value)
    result.update(
        mesh_identity=mesh,
        residual_convergence="converged",
        flow_regime="transient",
        physical_time_s=duration,
        time_step_refinement_factor=factor,
        time_step_s=duration / factor,
        time_steps=factor,
    )
    return result


def test_temporal_adequacy_needs_two_stable_pairs_on_same_mesh_and_duration():
    settings = verification()
    runs = [
        temporal_report(1.0, 1),
        temporal_report(1.01, 2),
        temporal_report(1.015, 4),
    ]
    result = assess_temporal_refinement(runs, settings)
    assert result["status"] == "pass"
    assert result["same_mesh"] is True
    assert result["same_physical_duration"] is True
    runs[-1]["mesh_identity"] = "different-mesh"
    assert assess_temporal_refinement(runs, settings)["status"] == "fail"


@pytest.mark.parametrize(
    "change",
    [
        {"physical_time_s": 0.005},
        {"residual_convergence": "not_converged"},
        {"conservation": {"status": "fail"}},
    ],
)
def test_temporal_stability_cannot_hide_changed_duration_or_failed_solution(change):
    runs = [temporal_report(1.0, 1), temporal_report(1.01, 2), temporal_report(1.015, 4)]
    runs[0].update(change)
    assert assess_temporal_refinement(runs, verification())["status"] == "fail"


@pytest.mark.parametrize("sizes", [[5, 2.5], [5, 5, 2.5], [5, 2.5, 3], [5, 2.5, 0]])
def test_invalid_mesh_sequences_are_rejected(sizes):
    with pytest.raises(ValidationError):
        verification(sizes)


def test_mesh_sequence_must_start_at_the_declared_initial_size():
    from test_analysis import structural

    with pytest.raises(ValidationError, match="First refinement mesh size"):
        StructuralArguments.model_validate(
            {**structural("bar", 5), "verification": verification([10, 5, 2.5])}
        )


def prepare_study(tmp_path):
    (tmp_path / "source.step").write_text("fixture")
    request = {
        "name": "analysis.structural",
        "arguments": {"size_mm": 5, "verification": verification([5, 3.5, 2.5])},
    }
    (tmp_path / "request.json").write_text(json.dumps(request))
    return request


def test_refinement_cancel_and_failure_keep_partial_solutions_unpublished(tmp_path, monkeypatch):
    prepare_study(tmp_path)
    calls = []

    def fake_single(directory, **kwargs):
        calls.append(directory)
        (directory / "results.vtu").write_text("first mesh")
        (directory / "worker.log").write_text("evidence")
        if len(calls) == 2:
            raise analysis.AnalysisFailure("native failure", "solving")
        return report()

    monkeypatch.setattr(analysis, "_run_single", fake_single)
    with pytest.raises(analysis.AnalysisFailure, match="Mesh refinement level 1"):
        analysis.run(tmp_path)
    assert not (tmp_path / "results.vtu").exists()
    assert (tmp_path / "refinement/level_000/results.vtu").exists()
    calls.clear()
    other = tmp_path / "cancel"
    other.mkdir()
    prepare_study(other)
    with pytest.raises(analysis.AnalysisCancelled):
        analysis.run(other, cancelled=lambda: bool(calls))
    assert len(calls) == 1
    assert not (other / "results.vtu").exists()


def test_finest_result_and_all_level_identity_are_preserved(tmp_path, monkeypatch):
    original = prepare_study(tmp_path)
    calls = []

    def fake_single(directory, **kwargs):
        settings = json.loads((directory / "request.json").read_text())
        assert settings["arguments"]["verification"]["mesh_sizes_mm"] is None
        calls.append(settings["arguments"]["size_mm"])
        (directory / "results.vtu").write_text(str(calls[-1]))
        return report(count=len(calls) * 100)

    monkeypatch.setattr(analysis, "_run_single", fake_single)
    result = analysis.run(tmp_path)
    assert calls == [5, 3.5, 2.5]
    assert result["mesh_adequacy"] == result["solution_adequacy"] == "pass"
    assert (tmp_path / "results.vtu").read_text() == "2.5"
    assert json.loads((tmp_path / "request.json").read_text()) == original
    assert len(result["refinement"]["levels"]) == 3
    assert json.loads((tmp_path / "report.json").read_text()) == result


def test_spatial_and_temporal_studies_keep_mesh_fixed_for_time_comparisons(tmp_path, monkeypatch):
    original = prepare_study(tmp_path)
    original["name"] = "analysis.fluid_internal"
    original["arguments"].update(
        transient={"time_step_s": 0.001, "time_steps": 4, "inner_iterations": 20},
        verification={
            **original["arguments"]["verification"],
            "time_step_refinement_factors": [1, 2, 4],
        },
    )
    (tmp_path / "request.json").write_text(json.dumps(original))
    calls = []

    def fake_single(directory, **kwargs):
        settings = json.loads((directory / "request.json").read_text())
        arguments = settings["arguments"]
        size = arguments["size_mm"]
        transient = arguments["transient"]
        factor = round(0.001 / transient["time_step_s"])
        calls.append((size, transient["time_step_s"], transient["time_steps"]))
        (directory / "results.vtu").write_text(f"{size}:{factor}")
        result = report(1 + (5 - size) * 0.001 + factor * 0.002, round(1000 / size))
        result.update(
            mesh_identity=f"mesh-{size}",
            residual_convergence="converged",
            flow_regime="transient",
            physical_time_s=transient["time_step_s"] * transient["time_steps"],
        )
        return result

    monkeypatch.setattr(analysis, "_run_single", fake_single)
    result = analysis.run(tmp_path)
    assert calls == [
        (5, 0.001, 4),
        (3.5, 0.001, 4),
        (2.5, 0.001, 4),
        (2.5, 0.0005, 8),
        (2.5, 0.00025, 16),
    ]
    assert result["mesh_adequacy"] == "pass"
    assert result["temporal_adequacy"] == "pass"
    assert result["solution_adequacy"] == "pass"
    assert result["refinement"]["status"] == "pass"
    assert (tmp_path / "results.vtu").read_text() == "2.5:4"
    assert (tmp_path / "temporal/level_000/request.json").is_file()
    assert json.loads((tmp_path / "request.json").read_text()) == original


def test_refinement_never_compares_different_source_or_runtime_identities():
    runs = [report(count=100), report(count=200), report(count=400)]
    runs[-1]["runtime_identity"] = "changed-worker-or-source"
    result = assess_refinement(runs, verification())
    assert result["status"] == "fail"
    assert result["input_and_runtime_consistent"] is False


def test_overflowing_finite_observables_cannot_be_serialized_as_valid_evidence():
    runs = [report(-1e308, 100), report(1e308, 200), report(1e308, 400)]
    with pytest.raises(ValueError, match="Nonfinite mesh comparison"):
        assess_refinement(runs, verification())

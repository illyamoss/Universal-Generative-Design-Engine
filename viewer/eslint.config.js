import eslint from "@eslint/js";
import tseslint from "typescript-eslint";

export default tseslint.config(eslint.configs.recommended, ...tseslint.configs.recommended, {
  files: ["src/**/*.ts", "e2e/**/*.ts"],
  languageOptions: {
    globals: {
      document: "readonly",
      window: "readonly",
      fetch: "readonly",
      requestAnimationFrame: "readonly",
      cancelAnimationFrame: "readonly",
      AbortController: "readonly",
      crypto: "readonly",
      Error: "readonly",
    },
  },
});

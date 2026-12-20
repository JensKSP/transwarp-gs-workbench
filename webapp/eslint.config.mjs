import js from "@eslint/js";
import globals from "globals";

export default [
  js.configs.recommended,
  {
    files: [".lint/web/**/*.js"],
    languageOptions: {
      ecmaVersion: 2023,
      sourceType: "script",
      globals: {
        ...globals.browser,
        URLSearchParams: "readonly",
      },
    },
    rules: {
      "no-redeclare": ["error", { builtinGlobals: false }],
      "no-unused-vars": ["warn", { argsIgnorePattern: "^_" }],
    },
  },
];

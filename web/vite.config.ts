import { fileURLToPath, URL } from "node:url"
import { formatter } from "@shikachuu/oxlint-config/oxfmt"
import { react as reactLint } from "@shikachuu/oxlint-config/react"
import tailwindcss from "@tailwindcss/vite"
import { tanstackRouter } from "@tanstack/router-plugin/vite"
import react from "@vitejs/plugin-react"
import { defineConfig, lazyPlugins } from "vite-plus"

const generatedOrVendored = [
  "dist/**",
  "openapi.json",
  "src/api/gen/**",
  "src/components/ai-elements/**",
  "src/components/ui/**",
]

export default defineConfig({
  fmt: {
    ...formatter,
    ignorePatterns: [...formatter.ignorePatterns, ...generatedOrVendored, "src/index.css"],
    sortTailwindcss: {
      ...formatter.sortTailwindcss,
      stylesheet: "./src/index.css",
    },
  },
  lint: {
    ...reactLint,
    ignorePatterns: [...reactLint.ignorePatterns, ...generatedOrVendored],
    jsPlugins: [
      ...reactLint.jsPlugins,
      { name: "vite-plus", specifier: "vite-plus/oxlint-plugin" },
      { name: "linguini", specifier: fileURLToPath(new URL("lint/plugins/linguini/index.ts", import.meta.url)) },
    ],
    rules: {
      ...reactLint.rules,
      "linguini/no-raw-palette-color": "error",
      "vite-plus/prefer-vite-plus-imports": "error",
    },
    overrides: [
      ...reactLint.overrides,
      {
        files: ["lint/plugins/*/index.ts"],
        rules: { "import/no-default-export": "off" },
      },
      {
        files: ["lint/plugins/**"],
        rules: { "linguini/no-raw-palette-color": "off" },
      },
      {
        files: ["lint/plugins/rule-tester.ts"],
        rules: { "vitest/valid-describe-callback": "off", "vitest/valid-title": "off" },
      },
      {
        files: ["src/routes/**"],
        rules: { "react/only-export-components": "off" },
      },
      {
        files: ["src/router.tsx"],
        rules: { "typescript/consistent-type-definitions": "off" },
      },
    ],
    options: {
      ...reactLint.options,
      typeAware: true,
      typeCheck: true,
    },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}", "lint/**/*.test.ts"],
    setupFiles: ["src/test/setup.ts"],
  },
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
  plugins: lazyPlugins(() => [tanstackRouter({ target: "react", autoCodeSplitting: true }), react(), tailwindcss()]),
})

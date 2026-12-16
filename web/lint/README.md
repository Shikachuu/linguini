# Lint and format config

The web app lints and formats with the presets from [`@shikachuu/oxlint-config`](https://github.com/Shikachuu/oxlint-config/tree/main/packages/oxlint-config). Its [RULESETS.md](https://github.com/Shikachuu/oxlint-config/blob/main/packages/oxlint-config/RULESETS.md) lists every rule each preset turns on.

## Usage

Vite+ reads lint and format settings from the `lint` and `fmt` blocks in `web/vite.config.ts`, so there is no `oxlint.config.ts` or `oxfmt.config.ts`. `vite.config.ts` spreads the `react` preset into `lint` and the `formatter` preset into `fmt`. On top of the presets it adds:

- The ignore patterns for build output and generated or vendored code: `dist`, `openapi.json`, `src/api/gen` (orval), `src/components/ui` (shadcn) and `src/components/ai-elements` (AI Elements). The formatter also skips `src/index.css` and reads it as the Tailwind stylesheet when it sorts classes.
- The `vite-plus/prefer-vite-plus-imports` rule, and the `typeAware` and `typeCheck` options on top of the preset's own `options`.
- The `linguini` plugin in `plugins/linguini`.
- Overrides for route files, `src/router.tsx` and the plugin code.
- `vitest/valid-describe-callback` and `vitest/valid-title` are off for `lint/plugins/rule-tester.ts`, which forwards RuleTester's titles and callbacks to vitest.

`vp check` runs both. `vp lint --fix` and `vp fmt` apply the fixes.

The presets need the oxlint and oxfmt versions that Vite+ bundles to match their peer ranges. Bump `vite-plus` together with `@shikachuu/oxlint-config`.

Plugin code imports the oxlint API from `vite-plus/lint/plugins` and `vite-plus/lint/plugins-dev`, never from `@oxlint/plugins` or `oxlint`. That way the plugins always use the oxlint copy that Vite+ runs.

## Custom rules

`linguini/no-raw-palette-color` reports Tailwind palette colours such as `text-green-600` and arbitrary colours such as `bg-[#be4a1b]` in string and template literals. App code uses the tokens in `src/index.css` instead. `black` and `white` are allowed. The rule is off in `lint/plugins`, whose rule tests contain these classes as fixtures.

The rule has RuleTester tests next to it, and `vp test` runs them with the app tests.

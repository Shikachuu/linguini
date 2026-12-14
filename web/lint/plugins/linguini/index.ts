import { eslintCompatPlugin } from "vite-plus/lint/plugins"

import { noRawPaletteColorRule } from "./rules/no-raw-palette-color.ts"

const linguiniPlugin = eslintCompatPlugin({
  meta: { name: "linguini" },
  rules: {
    "no-raw-palette-color": noRawPaletteColorRule,
  },
})

export default linguiniPlugin

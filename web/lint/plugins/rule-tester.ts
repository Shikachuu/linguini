import { RuleTester } from "vite-plus/lint/plugins-dev"
import { it, suite } from "vite-plus/test"

RuleTester.describe = (text, method) => {
  suite(text, method)
}

RuleTester.it = it

export const tester: RuleTester = new RuleTester({ languageOptions: { parserOptions: { lang: "ts" } } })

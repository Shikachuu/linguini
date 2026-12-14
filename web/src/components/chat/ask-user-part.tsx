import type { ToolUIPart } from "ai"
import { MessageCircleQuestionIcon } from "lucide-react"
import { useState } from "react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { askResult, askInput, MAX_ANSWER_CHARS } from "@/lib/ask"
import type { AskAnswer, AskOutput, AskQuestion } from "@/lib/ask"

type Choice = { selected: Array<string>; other: string }

const answerOf = (question: AskQuestion, choice: Choice): AskAnswer | null => {
  const other = choice.other.trim()

  if (other !== "") {
    return { header: question.header, custom_answer: other }
  }

  return choice.selected.length > 0 ? { header: question.header, selected: choice.selected } : null
}

const toggle = (question: AskQuestion, choice: Choice, label: string): Choice => {
  if (!question.multi_select) {
    return { selected: [label], other: "" }
  }

  const selected = choice.selected.includes(label)
    ? choice.selected.filter((picked) => picked !== label)
    : [...choice.selected, label]

  return { selected, other: "" }
}

const QuestionField = ({
  question,
  choice,
  onChange,
}: {
  question: AskQuestion
  choice: Choice
  onChange: (choice: Choice) => void
}) => (
  <fieldset className="grid gap-2">
    <legend className="mb-1 grid gap-1">
      <Badge variant="outline" className="w-fit">
        {question.header}
      </Badge>
      <span className="text-sm">{question.question}</span>
    </legend>
    {question.options.map((option) => (
      <label key={option.label} className="flex cursor-pointer items-start gap-2 text-sm">
        <input
          type={question.multi_select ? "checkbox" : "radio"}
          name={question.header}
          className="mt-1"
          checked={choice.selected.includes(option.label)}
          onChange={() => {
            onChange(toggle(question, choice, option.label))
          }}
        />
        <span>
          {option.label}
          {option.description !== undefined && option.description !== null && option.description !== "" && (
            <span className="block text-xs text-muted-foreground">{option.description}</span>
          )}
        </span>
      </label>
    ))}
    <Input
      aria-label={`Other answer for ${question.header}`}
      placeholder="Other…"
      maxLength={MAX_ANSWER_CHARS}
      value={choice.other}
      onChange={(event) => {
        onChange({ selected: event.target.value.trim() === "" ? choice.selected : [], other: event.target.value })
      }}
    />
  </fieldset>
)

const AskForm = ({ questions, onAnswer }: { questions: Array<AskQuestion>; onAnswer: (output: AskOutput) => void }) => {
  const [choices, setChoices] = useState<Array<Choice>>(() => questions.map(() => ({ selected: [], other: "" })))
  const answers = questions.map((question, index) => answerOf(question, choices[index] ?? { selected: [], other: "" }))
  const complete = answers.every((answer) => answer !== null)

  return (
    <form
      className="grid gap-4"
      onSubmit={(event) => {
        event.preventDefault()

        if (complete) {
          onAnswer({ answers: answers.filter((answer) => answer !== null) })
        }
      }}
    >
      {questions.map((question, index) => (
        <QuestionField
          key={question.header}
          question={question}
          choice={choices[index] ?? { selected: [], other: "" }}
          onChange={(choice) => {
            setChoices(choices.map((current, at) => (at === index ? choice : current)))
          }}
        />
      ))}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={!complete}>
          Send answers
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          onClick={() => {
            onAnswer({ cancelled: true })
          }}
        >
          Skip
        </Button>
      </div>
    </form>
  )
}

const Answered = ({ result }: { result: ReturnType<typeof askResult.safeParse> }) => {
  if (!result.success) {
    return <p className="text-sm text-muted-foreground">Answered</p>
  }

  if (result.data.kind === "closed") {
    return <p className="text-sm text-muted-foreground">{result.data.label}</p>
  }

  return (
    <dl className="grid gap-1 text-sm">
      {result.data.rows.map(({ header, answer }) => (
        <div key={header} className="flex gap-2">
          <dt className="text-muted-foreground">{header}:</dt>
          <dd>{answer}</dd>
        </div>
      ))}
    </dl>
  )
}

const Unanswered = ({ questions, streaming }: { questions: Array<AskQuestion>; streaming: boolean }) => (
  <>
    <ul className="grid gap-1 text-sm">
      {questions.map((question) => (
        <li key={question.header}>{question.question}</li>
      ))}
    </ul>
    {!streaming && <p className="text-sm text-muted-foreground">Not answered</p>}
  </>
)

const AskBody = ({
  part,
  questions,
  waiting,
  onAnswer,
}: {
  part: ToolUIPart
  questions: Array<AskQuestion>
  waiting: boolean
  onAnswer: (output: AskOutput) => void
}) => {
  if (part.state === "output-available") {
    return <Answered result={askResult.safeParse(part.output)} />
  }

  if (waiting) {
    return <AskForm questions={questions} onAnswer={onAnswer} />
  }

  return <Unanswered questions={questions} streaming={part.state === "input-streaming"} />
}

export const AskUserPart = ({
  part,
  waiting,
  onAnswer,
}: {
  part: ToolUIPart
  waiting: boolean
  onAnswer: (output: AskOutput) => void
}) => {
  const input = askInput.safeParse(part.input)

  if (!input.success) {
    return null
  }

  return (
    <section aria-label="Questions from the assistant" className="grid gap-3 rounded-lg border p-3">
      <h3 className="flex items-center gap-2 text-sm font-medium">
        <MessageCircleQuestionIcon className="size-4" aria-hidden />
        The assistant asks
      </h3>
      <AskBody part={part} questions={input.data.questions} waiting={waiting} onAnswer={onAnswer} />
    </section>
  )
}

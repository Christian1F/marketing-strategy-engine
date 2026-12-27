# AI Writes the Marketing Plan. Python Checks the Math.

Marketing Strategy Engine is a Python pipeline that turns a small business's intake answers and a scored growth audit into a marketing plan, a step-by-step work checklist and branded PDF reports.

I'm Christian Fields. I built it for my consultancy, [Five Legacy Solutions](https://fivelegacysolutions.com) (FLS).

> **What's in this repo:** the engine code, with sample data in place of the private parts. The production audit (210 checkpoints), pricing, playbook and contract wording stay private. The demo client is fictional.

## Why I built it

Large language models write fluent plans that quietly contradict themselves: budgets that don't add up, channels promised but never scheduled, facts the client never gave.

So this engine treats the model as a drafting tool. The model writes, and Python checks its work against the business rules before anything reaches a client.

## Try it without an API key

The demo client comes with saved plan files, so this makes no AI requests. You need Python 3.11 or newer.

```bash
git clone https://github.com/Christian1F/marketing-strategy-engine.git
cd marketing-strategy-engine
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run.py clients/example-home-cleaning
```

The PDFs land in [`output/example-home-cleaning/`](output/example-home-cleaning/), and copies are already there to browse.

| Client cover | Internal audit summary | Work checklist |
|---|---|---|
| ![Report cover](docs/images/report-cover.png) | ![Audit summary](docs/images/report-audit.png) | ![Playbook](docs/images/report-playbook.png) |

## How it works

```mermaid
flowchart LR
    I[Client intake] --> A[Audit scoring]
    W[Client website] --> A
    A --> S[AI stages:<br/>industry, business, customer,<br/>strategy, revenue system, playbook]
    S --> R[Rules in Python]
    R --> P[PDF reports]
    R --> Q[Questions for the owner]
    Q -. answers become facts .-> I
```

1. **Collect facts.** The engine reads the intake and the client's website (forms, booking tools, prices, analytics tags).
2. **Score the audit.** The AI can suggest a score for each checkpoint, and scores I change by hand are kept. Python does the math, drops checkpoints that don't apply, and picks a package.
3. **Draft the plan.** Six AI stages run in order. Later stages build on the validated output of earlier ones.
4. **Enforce the rules.** Python checks each draft and fixes or flags what's wrong.
5. **Ask about guesses.** Assumptions the AI flags become short yes/no questions. The owner's answers go into the intake as facts.
6. **Compare with real results.** Python checks the plan's close rate, lead count, average sale and cost per lead against the client's last 90 days, and flags any the business hasn't reached. If a number is missing, it asks the owner for it.
7. **Build the reports.** There's an internal copy, a client copy with internal scoring language removed, and a work checklist. A monthly cycle compares new numbers with the client's goals.

### The rules in action

I wrote the demo client's plan by hand and planted mistakes in it. This is what the engine printed the first time it ran:

```text
dropped add-on not on the eligible list: Podcast Launch project
corrected priority 2: later phase -> recommended package
corrected budget total to $1,300 (FLS + ads)
corrected budget fit: fits ($1,300 vs $1,500-$2,500 per month)
moved 'Measurement (every stage)' from 'Phase 2: Repeat and office work' to 'Phase 1: Foundation': ads start in phase 1, so tracking must be live first
```

The saved files now hold the corrected plan, so your run won't print these lines.

A plan can add up and still rest on a number the business has never hit. The demo plan keeps one mistake like that, so your run will print this:

```text
Plan vs. the last 90 days:
  [GAP] Close rate: the plan assumes 50%, but the last 90 days show 38%. At the real rate, it needs 1.3x the leads for the same number of customers. (Going from 10 to 30 recurring homes)
  [OK] Average sale: the plan uses $150; the last 90 days show $150. (The 12-month revenue goal)
```

The engine flags this one instead of fixing it, because only the owner can say whether a better close rate is realistic. The idea came from a reader's comment on LinkedIn.

## Engineering decisions

| Problem | What I did | Where |
|---|---|---|
| Model replies drift from the expected shape | Pydantic schemas validate every reply. A failed reply is retried once with the error included. | [`llm.py`](engine/llm.py), [`schemas.py`](engine/schemas.py) |
| Plans contradict themselves | Budget math, package scope and scheduling rules run in code | [`stages.py`](engine/stages.py) |
| A plan can add up but assume rates the client has never hit | Rates are compared with the client's last 90 days, and missing numbers are asked for, not guessed | [`reality.py`](engine/reality.py) |
| Providers fail or hit rate limits | One wrapper supports OpenAI, Anthropic and Gemini, with backoff on busy errors | [`llm.py`](engine/llm.py) |
| Re-running everything costs time and money | A SHA-256 fingerprint of the inputs means AI stages rebuild only when something changed | [`run.py`](run.py) |
| Several stages flag the same guess | Similar questions are merged with union-find, ranked and capped at seven | [`assumptions.py`](engine/assumptions.py) |
| Private details could leak | Contact and contract fields are left out of planning prompts, secrets live in `.env`, and real client folders are git-ignored | [`schemas.py`](engine/schemas.py), [`.gitignore`](.gitignore) |

## Run it with AI

```bash
cp .env.example .env
```

Add your provider, model name and API key to `.env`, then rebuild the demo plan from scratch:

```bash
python run.py clients/example-home-cleaning --fresh
```

## What's next

- **Brand and content stages:** positioning, brand voice, content pillars and a 30-day content calendar. The [schemas](engine/schemas.py) are written, and the stages come next.
- **Deeper website checks:** page speed and fuller metadata checks that feed the audit scores.
- **Web dashboard:** run the engine and review plans in a browser instead of the command line.

## Built with

Python, Pydantic, ReportLab, and the OpenAI, Anthropic and Gemini APIs.

---

More of my work: [github.com/Christian1F](https://github.com/Christian1F)

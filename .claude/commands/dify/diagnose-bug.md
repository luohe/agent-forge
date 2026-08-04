# /dify:diagnose-bug

Diagnose unclear bugs using reproduce → minimise → hypothesise → instrument → fix → regression-test.

## Usage

```text
/dify:diagnose-bug <symptom>
```

## Process

1. Use `dify-diagnosing-bugs`.
2. Establish observable failure and reproduction path.
3. Minimise the failing case.
4. Form evidence-backed hypotheses.
5. Add reversible instrumentation only if needed.
6. Propose or implement the smallest fix after root cause is identified.
7. Add regression coverage or state validation gap.

## Output

- Symptom.
- Reproduction steps.
- Minimal failing case.
- Hypotheses and evidence.
- Root cause.
- Fix plan.
- Regression test / validation.
- Remaining uncertainty.

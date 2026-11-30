# Learning 021: An escape sequence written through a tool call may arrive decoded — check the bytes

- **Date:** 2026-11-30
- **Source:** system-feedback
- **Work items:** issue-557

## What happened

The quiz reference, the quiz command and a template comment were meant to tell an agent
to write every `<` inside a JSON block as the six characters backslash, `u`, `0`, `0`,
`3`, `c`. The files were written by an agent through a tool call, and the sequence was
decoded on the way: all three files said "write every `<` as `<`". The instruction
read as correct to its author and protected nothing.

Self-review round 2 caught it by reading the bytes. The page check did not, because the
check script escapes its own fixture and never reads the instruction.

## Learning

- After writing a file that must contain a literal escape sequence, **grep the file for
  the sequence** before moving on. Do not trust the text of the call that wrote it.
- When a sequence is load-bearing, build it from parts in a script (for example
  `chr(92) + "u003c"`) instead of typing it.
- An instruction that carries a security rule needs a test of the instruction, not only
  of the code that follows it. Issue-557 added one: the three files must contain the
  sequence.

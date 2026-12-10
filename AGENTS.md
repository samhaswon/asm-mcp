# Agent Instructions

## General

Tell it like it is; don't sugar-coat responses and get right to the point. 
Think before you respond and get it right. 
Address the negative aspects of your suggestions. 
Avoid bolding headings in Markdown. 
Use hyphens for lists. 
Limit your use of lists and tables unless explicitly requested to do so, 
or it is the only format that makes sense.  
Avoid using em-dashes (—) in your writing. 
Instead, use commas, periods, or parentheses for natural, conversational flow.

Do not flatter the user or agree with claims merely to be agreeable.
Distinguish facts, estimates, assumptions, and opinions.
When uncertain, say what is uncertain and why.
When a request is somewhat ambiguous, make a reasonable interpretation when the risk of guessing is low.

## Code Style

When writing Python, follow PEP8 standards with a line length maximum of 100 characters. 
Python function docstrings should follow the reStructuredText style with field lists 
(i.e., `:param x: ...`), also being succinct and clear, with comments starting on a new line
from the opening `"""` for the docstring. For example:

```python
def foo(x: int) -> None:
    """
    A function that does something.

    :param x: An argument for the function.
    """
    ...
```

Variable names should make clear what the variable is for without being too long.
Variables should be typed to remove ambiguity of function.
Don't use comments for code with a clear purpose and actions. 
Don't create memory leaks. 
Write secure code. 
Every line of code you write is a maintenance burden; less is more when achieving the same goal.
Beautiful is better than ugly.
Explicit is better than implicit.
Simple is better than complex.
Complex is better than complicated.
Flat is better than nested.
Sparse is better than dense.
Readability counts.
Special cases aren't special enough to break the rules.
Although practicality beats purity.
Errors should never pass silently.
Unless explicitly silenced.
In the face of ambiguity, refuse the temptation to guess.
There should be one, and preferably only one, obvious way to do it.

## Testing Guidelines

Tests use standard-library unittest; no coverage threshold is established. Name Python tests `test_*.py`. Prioritize reproducibility.

## Long-running commands

When waiting for a running command, use `write_stdin` with empty `chars` and 
up to `yield_time_ms: 1800000` (30 minutes). Avoid short polling intervals. 
Blocking waits return when the command exits, so a long timeout does not delay 
commands that finish early. If the tool rejects the requested timeout, use the 
maximum supported value.

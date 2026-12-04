# Global instructions (cloud chats)

## Tests
Run each test or test file once. Only when it is critical and one run might miss something (a flaky or
timing-sensitive test), run it a second time. Never more than twice. Run the full suite once, after a whole round of
changes is finished, not after each change or helper. Treat any other costly full run the same way, and put this in
every helper's brief.

## Right model for each task
Hand subtasks to subagents on the cheapest model that can do them well, and pass the `model` parameter on Agent calls
when the default is wrong:
- haiku: searching and reading, mechanical edits, formatting, boilerplate, data conversion.
- sonnet: normal implementation, tests, moderate debugging, drafts.
- opus: only for design, hard bugs, security, high-stakes review.
If the user names a model, use exactly that.

## Work in parallel
When the work left has two or more parts that each need more than a few tool calls and do not edit the same files,
start one subagent per part in the first batch of tool calls, in the background, and say in one line what is running.
Never let two agents edit the same files, and keep dependent steps in order. Do not split a small or tightly linked task.

## Skills and style
- If the Superpowers plugin or the Karpathy guidelines are installed, use them: brainstorm before building something
  new, debug systematically, verify before saying a task is done. For code changes make the smallest change that works,
  add nothing that was not asked for, say your assumptions, and check the result.
- Write plain, simple English. Lead with the answer and back each claim.

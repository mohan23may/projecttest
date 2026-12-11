# Third-party notices

The reviewer agents in `.claude/agents/` are adapted from ECC
(https://github.com/affaan-m/ECC, commit 4adeee6, files under `agents/`).
They were changed to fit this repository: the model pin, links to ECC's own
skills and agents, and tools this repo doesn't use were removed, and an
"AI Cloud project rules" section was added to each.

| File here | ECC source |
|---|---|
| fastapi-reviewer.md | agents/fastapi-reviewer.md |
| database-reviewer.md | agents/database-reviewer.md (itself crediting Supabase's postgres-best-practices, MIT) |
| mle-reviewer.md | agents/mle-reviewer.md |
| security-reviewer.md | agents/security-reviewer.md |
| python-reviewer.md | agents/python-reviewer.md |
| react-reviewer.md | agents/react-reviewer.md |

No ECC hooks, MCP configuration, installer or scripts are included.

## ECC license

MIT License

Copyright (c) 2026 Affaan Mustafa

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

# Third-party notices

This project includes code and prompt/rule adaptations from the following
open-source project. Their license notices are reproduced below as required.

## Freefall

- Repository: https://github.com/walidboulanouar/freefall
- License: MIT
- Copyright (c) 2026 Freefall contributors

Adapted parts:

- `src/voice_computer_use/execution/screen_diff.py` — screen-change gate
  (thumbnail diff, local-cell diff, caret-blink suppression) adapted from
  Freefall `src/freefall/capture/gate.py`.
- `src/voice_computer_use/security/agent_guard.py` — password-manager
  protected app list and dangerous window/system key combos informed by
  Freefall's `PasswordManagers` / `safety/gate.py`; squashed-name matching
  idea adapted from Freefall's password manager matching.
- Prompt guidance about untrusted screen/accessibility text (prompt-injection
  defense) adapted from Freefall `src/freefall/brain/prompt.py`.

```
MIT License

Copyright (c) 2026 Freefall contributors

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
```

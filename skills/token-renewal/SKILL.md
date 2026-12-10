---
name: token-renewal
description: Renew a Canvas API token when the user asks or Canvas returns HTTP 401. Use the local token popup and verify that Canvas accepts the replacement.
---

# Canvas token renewal

If a Canvas operation returns HTTP 401, stop, report that Canvas refused
authentication, and offer to renew the token. Wait for the user to accept that
offer. A direct request to renew the token is enough to begin. For other Canvas
errors, report the error and follow the course's existing recovery rules.

1. Tell the user before opening the token popup. Ask them to go to **Account →
   Settings → New Access Token** in Canvas, set an expiration date, and paste the
   new token into the popup. The user operates Canvas in their own browser.
2. Run `uv run python lib/tools/cb_enter_token.py --popup` from the toolbox or
   the installed course folder. Use `--base-url` with the user's Canvas address
   if the tool reports that it needs one. Confirm which address is correct if
   the tool reports an existing address mismatch. Run in the background or
   allow 11 minutes for the popup. The tool checks the token with Canvas before
   saving it to the user's owner-only token file.
3. If the popup is unavailable or cannot open, tell the user that the token
   file will open in a plain system editor. Run the same tool with `--open`
   instead of `--popup`. Ask the user to replace the value after
   `CANVAS_API_TOKEN=`, save, close the editor, and tell you when they are done.
   Then run `uv run python lib/tools/cb_enter_token.py --check`. Stop and report
   if the token file cannot be made owner-only. Treat a cancelled or timed-out
   popup as a stop and wait until the user is ready to try again.
4. Report whether Canvas accepted the replacement and whether it was saved.
   Keep any interrupted Canvas write subject to its own read-back and
   confirmation rules.

Keep the token in `~/.canvas/config`. Let the tool handle the file. Keep the
token out of chat, command arguments, course `.env` files, and logs. Keep the
token file out of VS Code and other editors with AI access. If the user pastes a
token in chat, tell them to revoke it in Canvas and create a new one.

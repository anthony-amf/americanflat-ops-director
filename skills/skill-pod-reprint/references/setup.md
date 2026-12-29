# Setup before first use (for the person, not Claude)

The skill is a set of instructions. It is not a lock. Set these in your own Claude first:

1. **Keep the Shopify connector read-only.** If your Claude app lists tool permissions for the connector, set every tool that changes store data to blocked. Do not grant write access for reprints; they are done in the browser.
2. **Keep the browser on ask-before-acting.** Do not use a mode that acts without asking. Approve the final reprint submit yourself.
3. **Run reprints in their own chat**, not mixed with ticket replies, so text in a customer ticket cannot steer the browser.
4. **Watch the first few runs** from start to finish.

A browser signed in as you can click anything you can. The connector settings in step 1 do not limit it, so steps 2 to 4 matter.

## Example: what John's setup blocks (Claude Code)

- Shopify connector tools that change the store, upload files or publish themes: denied.
- BigQuery write tool on the connector: denied. `bq` write commands in the terminal (Bash or PowerShell): blocked by a hook.
- These do not cover browser clicks or Slack messages.

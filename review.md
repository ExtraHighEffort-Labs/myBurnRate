Written by the price feed; it updates itself and closes when nothing is left.

### Prices that need a decision

The live feed did not apply these. Set the card in `pricing/*.yaml` from the official page.

- `openrouter:deepseek/deepseek-v4.1-flash-1214` was not changed: input moved from $0.034 to $0.15
- `openrouter:thinkingmachines/inkling-2-small` was not changed: cached input moved from $0.03 to $0.19
- `openrouter:deepseek/deepseek-v4.1-flash-1017` was not changed: cached input moved from $0.00294 to $0.0111
- `openrouter:inclusionai/ling-3.1-flash` was not changed: input moved from $0.075 to $0.4
- `openrouter:z-ai/glm-5.2` was not changed: input moved from $0.62 to $0.065
- `openrouter:qwen/qwen3.5-plus-20260420` was not changed: cached input moved from $0.3 to $0.03
- `openrouter:qwen/qwen3.6-flash` was not changed: cached input moved from $0.1875 to $0.01875
- `openrouter:qwen/qwen3.6-27b` was not changed: cached input moved from $0.1 to $0.32
- `openrouter:qwen/qwen3.6-plus` was not changed: cached input moved from $0.325 to $0.0325
- `openrouter:minimax/minimax-m2.7` was not changed: cached input moved from $0.042 to $0.6
- `openrouter:openai/gpt-oss-120b` was not changed: cached input moved from $0.0185 to $0.09

### Pages without automatic reading

Compare the page with the cards.

- opencode-zen: prices on https://opencode.ai/docs/console/models changed on 2027-01-01

### Pages that cannot be read

The cards stay as they are until the reader in `scripts/price_sources.py` is updated.

- xai could not be read since 2026-12-31T23:44:07Z: PageChanged: unexpected model row 'grok-5-beta (Beta) (< 256k prompt tokens)'

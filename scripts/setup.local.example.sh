# Copy to scripts/setup.local.sh (git-ignored) and fill in your values:
#   cp scripts/setup.local.example.sh scripts/setup.local.sh && chmod 600 scripts/setup.local.sh
# Never put tokens or API keys here — setup.sh asks for those (hidden input).
OFFICE_LLM="http://LLM-HOST:4000/v1"    # office LLM, OpenAI-compatible, ends in /v1
OFFICE_MODEL=""                         # model name as `timelog models` lists it
OFFICE_GITLAB="https://gitlab.com"      # or your company GitLab server
MY_EMAIL="you@company.com"              # work Google account (chat + meetings)

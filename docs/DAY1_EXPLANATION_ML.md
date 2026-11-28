# ഒന്നാം ദിവസം ചെയ്ത കാര്യങ്ങൾ (Day 1)

## ലക്ഷ്യം
Git commit-കൾ വായിച്ച്, ഓഫീസിലെ local LLM ഉപയോഗിച്ച് timesheet ഉണ്ടാക്കുന്ന `timelog` എന്ന tool ആണ് നമ്മൾ നിർമ്മിക്കുന്നത്. ആദ്യ ദിവസത്തെ ലക്ഷ്യം രണ്ടാണ്: tool install ചെയ്യാൻ കഴിയണം, ഏത് commit-ഉം ശരിയായി വായിക്കാൻ കഴിയണം. LLM ഭാഗം രണ്ടാം ദിവസമാണ്.

---

## 1. Project setup — `pyproject.toml`
**എന്ത്:** Project-ന്റെ പേര്, version, ആവശ്യമുള്ള libraries (typer, rich, pydantic, openai മുതലായവ) എന്നിവ എഴുതിയ file.
**എന്തിന്:** `pip install -e .` ചെയ്യുമ്പോൾ ആവശ്യമുള്ളതെല്ലാം install ആകാനും, terminal-ൽ `timelog` എന്ന command നേരിട്ട് ഉപയോഗിക്കാനും.

## 2. Settings — `config.py`
**എന്ത്:** `~/.config/timelog/config.toml` എന്ന file-ൽ നിന്ന് settings വായിക്കുന്നു: LLM-ന്റെ address, model-ന്റെ പേര്, ഒഴിവാക്കേണ്ട files എന്നിവ.
**എന്തിന്:**
- File ഇല്ലെങ്കിലും default values വെച്ച് tool പ്രവർത്തിക്കും.
- Settings-ൽ അക്ഷരത്തെറ്റ് ഉണ്ടെങ്കിൽ (ഉദാ: `modle`) വ്യക്തമായ error കാണിക്കും.
- **API key** file-ൽ സൂക്ഷിക്കുന്നില്ല, environment variable-ൽ നിന്ന് മാത്രമേ എടുക്കൂ. Key ആരുടെയും കയ്യിൽ എത്താതിരിക്കാനാണ് ഇത്.

## 3. Data രൂപങ്ങൾ — `models.py`
**എന്ത്:** നാല് data structures:
- `CommitInfo`: ഒരു commit-ന്റെ വിവരങ്ങൾ
- `LLMResult`: LLM തിരിച്ചു തരേണ്ട ഉത്തരം
- `TimelogEntry`: save ചെയ്യുന്ന timesheet entry
- `BranchSummary`: ഒരു branch-ന്റെ ആകെ സംഗ്രഹം

**എന്തിന്:** ഓരോ data-യുടെയും രൂപം ഉറപ്പാക്കാൻ. ഉദാഹരണത്തിന്, LLM പറയുന്ന സമയം 0.25-നും 12 മണിക്കൂറിനും ഇടയിലാണോ എന്ന് pydantic തനിയെ പരിശോധിക്കും.

## 4. Git വായിക്കൽ — `git_reader.py` (ഏറ്റവും പ്രധാന ഭാഗം)
**എന്ത്:** `git` commands run ചെയ്ത് ഒരു commit-ൽ നിന്ന് ഇവ എടുക്കുന്നു: author, തീയതി, message, മാറിയ files, ഓരോ file-ലും കൂട്ടിയതും (+) കളഞ്ഞതുമായ (−) വരികൾ, diff.

| Function | ചെയ്യുന്നത് |
|---|---|
| `get_commit` | ഒരു commit-ന്റെ എല്ലാ വിവരങ്ങളും |
| `branch_commits` | ഒരു branch-ൽ മാത്രമുള്ള commits, പഴയതിൽ നിന്ന് പുതിയതിലേക്ക് |
| `range_commits` | `A..B` ഇടയിലുള്ള commits |
| `current_branch`, `repo_name` | ഇപ്പോഴത്തെ branch-ന്റെയും repo-യുടെയും പേര് |

**എന്തിന് ചില files ഒഴിവാക്കുന്നു:**
- `*.lock`, `dist/*`, images പോലുള്ളവ വലുതും അർത്ഥമില്ലാത്തതുമാണ്. LLM-നെ അവ ആശയക്കുഴപ്പത്തിലാക്കും.
- `.env`, `*.key`, `*.pem` എന്നിവയിൽ **രഹസ്യങ്ങൾ (passwords, keys)** ഉണ്ടാകാം. അതുകൊണ്ട് config-ൽ എന്തു പറഞ്ഞാലും ഇവ ഒരിക്കലും LLM-ലേക്ക് അയയ്ക്കില്ല.
- ഒഴിവാക്കിയ files-ന്റെ പേരും +/− എണ്ണവും പട്ടികയിൽ ഉണ്ടാകും. അങ്ങനെ മാറ്റത്തിന്റെ യഥാർത്ഥ വലുപ്പം LLM-ന് അറിയാം, സമയം കണക്കാക്കാൻ അത് ആവശ്യമാണ്.

**Errors:** Git repo അല്ലാത്ത folder ആണെങ്കിൽ "Not a git repository" എന്നും, തെറ്റായ commit ID ആണെങ്കിൽ "Commit 'X' not found" എന്നും കാണിക്കും.

## 5. Commands — `cli.py`
**എന്ത്:**
- `timelog --version`: version കാണിക്കും
- `timelog show HEAD`: ഒരു commit-ൽ നിന്ന് tool എന്ത് വായിക്കുന്നു എന്ന് കാണിക്കും (debug)
- `timelog config`: settings കാണിക്കും, API key set ചെയ്തിട്ടുണ്ടോ എന്നും പറയും

**എന്തിന്:** LLM ചേർക്കുന്നതിന് മുമ്പ്, Git-ൽ നിന്ന് ശരിയായ വിവരങ്ങളാണ് കിട്ടുന്നതെന്ന് കണ്ണുകൊണ്ട് ഉറപ്പാക്കാൻ.

## 6. Tests — `tests/`
**എന്ത്:** ഓരോ test-ഉം ഓടുമ്പോൾ ഒരു താൽക്കാലിക Git repo ഉണ്ടാക്കുന്നു. അതിൽ `main` branch-ഉം, 5 commits ഉള്ള `feature` branch-ഉം, ഒരു merge commit-ഉം ഉണ്ട്. ആകെ 37 tests ഉണ്ട്, **എല്ലാം pass ആയി**.
**എന്തിന്:** Code ശരിയാണെന്ന് തെളിയിക്കാൻ. പിന്നീട് മാറ്റങ്ങൾ വരുത്തുമ്പോൾ പഴയ ഭാഗങ്ങൾ പൊട്ടിയിട്ടില്ലെന്ന് ഉറപ്പാക്കാനും.
(ഒരു test ആദ്യം fail ആയിരുന്നു. Test-ലെ file വളരെ ചെറുതായിരുന്നതുകൊണ്ട് Git അതിനെ rename ആയി കണ്ടില്ല. File വലുതാക്കി ശരിയാക്കി.)

## 7. Install ചെയ്യൽ — `.venv`
**എന്ത്:** Project-നു വേണ്ടി മാത്രമുള്ള ഒരു Python environment ഉണ്ടാക്കി.
**എന്തിന്:** System-ലെ മറ്റ് Python packages-ഉമായി കൂടിക്കലരാതിരിക്കാൻ. ഈ computer-ലെ Python snap-ന്റെ ഉള്ളിലായതുകൊണ്ട് ഒരു ചെറിയ workaround വേണ്ടിവന്നു (`PIP_PREFIX` ഒഴിവാക്കി).

---

# GitHub-ലേക്ക് അയച്ചത്

| ഘട്ടം | Command | എന്തിന് |
|---|---|---|
| 1 | `git init` | Folder-നെ Git repository ആക്കാൻ |
| 2 | `git add` + `git commit` | ഇപ്പോഴത്തെ എല്ലാ files-ന്റെയും ഒരു snapshot സൂക്ഷിക്കാൻ |
| 3 | GitHub-ൽ empty repo | Code online-ൽ സൂക്ഷിക്കാനുള്ള സ്ഥലം |
| 4 | `git remote add origin ...` | Local repo-യെ GitHub repo-യുമായി ബന്ധിപ്പിക്കാൻ |
| 5 | SSH key | Password ഇല്ലാതെ "ഇത് ഞാനാണ്" എന്ന് GitHub-നെ അറിയിക്കാൻ |
| 6 | HTTPS → SSH ആക്കി | HTTPS address username ചോദിക്കും, SSH key ഉപയോഗിക്കില്ല. അതുകൊണ്ടാണ് push നടക്കാതിരുന്നത് |
| 7 | `git push -u origin main` | Commits GitHub-ലേക്ക് upload ചെയ്യാൻ |

**ഇനി ദിവസവും:** code മാറ്റുക → `git add -A` → `git commit -m "സന്ദേശം"` → `git push`

---

# അടുത്തത്: രണ്ടാം ദിവസം
`get_commit()` തരുന്ന `CommitInfo` LLM-ലേക്ക് അയയ്ക്കും. LLM task-ന്റെ വിവരണവും **എടുത്ത സമയവും (hours)** തിരിച്ചു തരും. `timelog commit HEAD` എന്ന പ്രധാന command അന്ന് തയ്യാറാകും.

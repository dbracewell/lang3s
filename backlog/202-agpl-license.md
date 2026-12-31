status: approved
approved_by: David Bracewell
approved_hash: 635df0f5066c90fb90ffe277fbd8ad4ec670361b8897f2a42892739316302753

# 202-agpl-license License Lang3s under the AGPL
Depends on: none

## User story
As the maintainer, I want Lang3s under the GNU Affero General Public License v3.0 so that anyone who offers a modified version over a network must share its source.

## Context
Lang3s is GPL-3.0-or-later now. The maintainer is the only author apart from Dependabot, and no version has been released. The new license keeps "or later": `AGPL-3.0-or-later`.

## Acceptance criteria
- [ ] `LICENSE` is the unchanged text of https://www.gnu.org/licenses/agpl-3.0.txt.
- [ ] Every `pyproject.toml` and `package.json` that names `GPL-3.0-or-later` names `AGPL-3.0-or-later` instead.
- [ ] The root, backend and frontend READMEs name `AGPL-3.0-or-later` and link to `LICENSE`. The root README also says in one sentence that whoever runs a modified version for others over a network must offer them its source.
- [ ] The notice in the models image says that the models are not covered by the AGPL license of the Lang3s code.
- [ ] Licenses of third-party data, models and packages are unchanged.

## Out of scope
- A link to the source code in the app.
- Publishing a new models image.
- License headers in source files.
- Changing finished or archived stories.

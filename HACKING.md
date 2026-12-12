# Working on the ubuntu.com project

The ubuntu.com codebase is a [Flask](https://flask.palletsprojects.com/) app, which builds on our own [flask-base](https://pypi.org/project/canonicalwebteam.flask-base/), [templatefinder](https://pypi.org/project/canonicalwebteam.templatefinder/), [blog](https://pypi.org/project/canonicalwebteam.blog/) and [search](https://pypi.org/project/canonicalwebteam.search/) packages.

We use [Yarn](https://yarnpkg.com/lang/en/) for building static files like CSS through [`package.json` scripts](https://yarnpkg.com/lang/en/docs/package-json/#toc-scripts).

## Running the site

### With Taskfile (recommended)

The recommended way to run the site is with [Taskfile](https://taskfile.dev/):

```bash
# Install Taskfile (see https://taskfile.dev/docs/installation for other options)
sudo snap install task --classic

# Build dependencies and run the server
task
```

To see all available tasks:

```bash
task --list
```

### With dotrun (deprecated)

> [!WARNING]
> `dotrun` is no longer used in CI and is being phased out. New contributors should use Taskfile.

If you still rely on `dotrun`:

```bash
sudo snap install dotrun
dotrun  # Build dependencies and run the server
```

To learn about `dotrun`'s options:

```bash
dotrun --help
```

### With GitHub Codespaces

This repository includes a [devcontainer](.devcontainer/devcontainer.json) configuration.

Creating the codespace installs Taskfile, mise, Python and Node.js, the project dependencies, and builds the static assets. Once it has finished, start the site with:

```bash
task
```

Once built you will be prompted to open the application in browser. You can also navigate to it manually at `https://<codespace-name>-8001.app.github.dev`.

> [!NOTE]
> Some pages and sections rely on external APIs that need keys, such as Discourse, Google Search or Marketo. These won't work unless you add the keys to `.env.local`.

### Running the site with native python

Since the site is basically a Flask app, you can also run the site in the traditional way using [python 3](https://docs.python.org/3/) and [venv](https://docs.python.org/3/library/venv.html?highlight=venv#module-venv):

```bash
python3 -m venv env
source env/bin/activate
pip install -r requirements.txt
./entrypoint 127.0.0.0:8001
```

Now browse to the site at <http://127.0.0.1:8001>. If it looks a bit odd, it's probably because you haven't built sass - see below.

You can run `deactivate` to shutdown the virtual environment when you are done.

### Building Sass

The CSS needs to be built from the `static/css/styles.scss` file. This in turn requires [vanilla-framework](https://github.com/canonical-web-and-design/vanilla-framework).

If you can't build using the `./run build` command, you can pull down dependencies this using `yarn`:

```bash
yarn install
```

Then you can use the built in scripts to build or watch the Sass:

```bash
yarn run build  # Build the Sass to CSS then exit
yarn run watch  # Dynamically watch for Sass changes and build CSS
```

### Overriding Yarn modules

You can use the `./run` script to use Node modules from a local folder on a one-time basis, instead of the modules declared in `package.json`, as follows:

```bash
./run --node-module $HOME/projects/vanilla-framework watch  # Build CSS dynamically, using a local version of vanilla-framework
```

### Overriding Python packages

If you're maintaining one of the Canonical web team's Python packages (e.g. `canonicalwebteam.flask-base`, `canonicalwebteam.templatefinder`, `canonicalwebteam.blog`, `canonicalwebteam.search`) and want to test local changes against ubuntu.com without publishing a release, pass `MOUNT=<path>` to any Python-running task. The `start`, `build`, `test-python`, and `lint-python` tasks prepend that path to `PYTHONPATH`, so Python loads modules from your local checkout instead of the installed version:

```bash
task start MOUNT=$HOME/projects/canonicalwebteam.flask-base
task test-python MOUNT=$HOME/projects/canonicalwebteam.blog
```

`MOUNT` is opt-in — leave it unset for normal runs. CI never sets it.

## Making changes to the site

Guides for making changes to the ubuntu.com codebase.

### Navigation

The basic navigation structure of the site is listed in `navigation.yaml`. This file lists all the top-level section pages and their children and grandchildren. The top menu, footer menu and breadcrumb navigation are all built from this list.

An example of the file structure can be found at the top of the [file](https://github.com/canonical/ubuntu.com/blob/main/navigation.yaml).

If a child is "hidden", then it won't be displayed in the navigation menus, either in the top nav, the footer nav, or in the breadcrumb nav on other pages.

#### How it works

The `navigation.yaml` file is read [in `webapp/context.py`](https://github.com/canonical/ubuntu.com/blob/main/webapp/context.py). A function `get_navigation` is created and then made available to all Jinja templates.

For each dropdown window we use a separate file which individually calls the `get_navigation` script, passing the specific section of the navigation it wants to build. This allows us to load each dropdown, seen [here](https://github.com/canonical/ubuntu.com/tree/main/templates/templates/navigation), as needed and saves on initial load times.

The navigation is supported by [navigation.js](https://github.com/canonical/ubuntu.com/blob/main/static/js/src/navigation.js) for its functionality. In the case where JS is not available we make a [static version](https://github.com/canonical/ubuntu.com/blob/main/templates/templates/navigation/navigation-nojs.html) under the `/navigation-nojs` endpoint.

### Mobile nav header

On mobile we have a pattern of showing the section title next to the logo, e.g.

![Section title example](https://assets.ubuntu.com/v1/bb50217a-Screenshot+from+2020-02-04+15-29-36.png)

For the most part this will happen automatically as long as the subpages (/appliance/community) are in `navigtation.yml` as children. In some cases this isn't possible due to dynamically created content such as tutorials. In this case you can set the `section_title` and `section_path` variables in the template e.g.

```
{% set section_title="Tutorials" %}
{% set section_path="/tutorials" %}

{% block content %}
{% endblock %}
```

### Updating VCR Cassettes

Some tests use [VCR.py](https://vcrpy.readthedocs.io/) to record and replay HTTP interactions (cassettes). When APIs change or new tests are added, you may need to re-record the cassettes.

To update cassettes, run the tests with the `VCR_RECORD_MODE` environment variable set to `all`:

```bash
# Record new cassettes
VCR_RECORD_MODE=all task test-python
```

Alternatively, add `VCR_RECORD_MODE=all` to your `.env.local` file temporarily while re-recording.

After recording, verify the tests pass without the environment variable (using the recorded cassettes):

```bash
task test-python
```

**Note:** Cassettes are stored in `tests/cassettes/` (and `tests/playwright/cassettes/` for the Playwright cassette below). Review the changes before committing to ensure no sensitive data was recorded.

#### Playwright cassette

The Playwright job in CI has no Discourse credentials, so the server it tests serves every Discourse data-explorer request (the only Discourse endpoint that needs an admin API key) from `tests/playwright/cassettes/engage.yaml`. The workflow switches this on by adding

```bash
GUNICORN_CMD_ARGS=-c tests/playwright/cassette.py
```

to `.env.local`, which makes every gunicorn worker replay the cassette (`tests/playwright/cassette.py`). All other requests, including the public Discourse endpoints behind the docs pages, are unaffected. Playback matches on method, URL and request body, so any new filter combination the engage tests navigate to needs re-recording.

To re-record you need real `DISCOURSE_API_KEY` and `DISCOURSE_API_USERNAME` values in `.env.local`. Stop any running server, then start the recorder, which serves the site single-process on port 8001:

```bash
dotrun exec python3 -m tests.playwright.cassette
```

In another terminal, drive the pages you want recorded:

```bash
yarn playwright test tests/playwright/tests/engage.spec.ts --workers=1
```

Stop the recorder with Ctrl+C; the cassette is written on exit. API keys, usernames and session cookies are stripped from the recording, but review the diff before committing. To verify playback, add the `GUNICORN_CMD_ARGS` line above to `.env.local`, start the project with `dotrun`, run the spec again, then remove the line.

### Working on Credentials

If you want to work on [Credentials](https://ubuntu.com/credentials) you need to add some environment vars into your `.env.local`.
If you have a TrueAbility account with API access enabled, you can find your API key in [Settings](https://app3.trueability.com/settings).


```
TRUEABILITY_URL="https://app3.trueability.com"
TRUEABILITY_API_KEY=<trueability_api_key>
BADGR_URL=https://api.test.badgr.com
BAGDR_USER=<badgr_user>
BADGR_PASSWORD=<badgr_password>
```

### JavaScript

Parts of this site use [React Query](https://react-query.tanstack.com/overview) to manage data from the API.

To enable the React Query devtools you need to add `NODE_ENV="development"` to your `.env.local` file or run: `NODE_ENV="development" task`.

### Visual regression testing (Percy)

Percy runs visual regression snapshots on PRs and on every merge to `main`, but only when the diff touches files that can affect rendered output (SCSS, JS source, templates, nav YAMLs, snapshot config, `package.json`/`yarn.lock`). See [.github/PERCY.md](.github/PERCY.md) for the full behaviour, watched-paths list, and how to force a run via the `run-percy` label.

### Link checker notifications

When the `Links on ubuntu.com live` workflow still finds broken links after its retries, `scripts/check_links.py` (which collects the links on the site's pages and checks them with [lychee](https://github.com/lycheeverse/lychee), using the configs in `.lychee/`) writes a report of them and the pages they are on. `scripts/notify-dead-links.sh` sends it to [webbot](https://github.com/canonical/webteam-webbot), which reads the "Page owner" row of each page's copydoc (the `<meta name="copydoc">` tag), sends the owner a direct message, and lists the copydocs whose owner it could not find in `web-alerts`.

The workflow needs two repository secrets, `BOT_DEAD_LINKS_URL` (the webbot `/webhooks/dead-links` URL) and `BOT_DEAD_LINKS_TOKEN`. Without them the step does nothing.

Direct messages to page owners are off by default. To turn them on, set the repository variable `LINK_CHECKER_NOTIFY_PAGE_OWNERS` to `true` (**Settings → Secrets and variables → Actions → Variables**). Set it to anything else, or delete it, to turn them off again. The change applies from the next run and needs no code change. While they are off, the copydocs without an owner are still listed in `web-alerts`.

Webbot has a second switch, `dead_links.send_direct_messages` in its config, which must also be `true` for any direct message to be sent. It is the master switch, and a change there is a change to the bot's deployment configuration.

Two kinds of findings are reported in `web-alerts` rather than to an owner. A link broken on more than 10 pages (a footer link, for example) is listed once with its page count, instead of in every page's list. A page that could not be fetched is listed as such, because its copydoc is then unknown. If webbot cannot post to `web-alerts` it answers with an error and the step fails, which is visible in the run. The step is limited to 10 minutes, and each page fetch and the request to webbot have their own time limits.

## Linting / formatting

When making changes to the codebase please make sure it's properly formatted and linted.
[Our standards](https://webteam.canonical.com/practices) suggest that our editors should be configured in the following ways:

- Python files should be formatted with `black` on save, and checked with `flake8`
- JS files should be formatted with `prettier` and checked with `eslint`
- CSS files should be formatted with `prettier` and checked with `stylelint`
- Jinja templates should be formatted and checked with `djLint`

These tools should take their configuration from files stored in our codebases, e.g. `.eslintrc.js`. Additionally, editor settings (indentation etc.) for particular types of files should be picked up from `.editorconfig` files if they exist in the codebase.

### Installing tools

First install the necessary tools globally:

``` bash
sudo apt update && sudo apt install python3-pip nodejs
# (for macOS hopefully these can be installed with brew instead?)
sudo pip3 install black flake8
sudo npm install -g prettier eslint stylelint
```

djLint is missing from that list on purpose. Its version is pinned in
`requirements.txt`, because djLint's formatting output changes between releases
and two people on different versions will undo each other's work.

Which copy your editor uses depends on how you run the project. The editor
extensions below do not bundle djLint; they run whichever one they find,
preferring a usable project virtualenv.

- **With Taskfile**, `.venv` is on your machine and your editor uses the pinned
  version. `install-python` is fingerprinted against `requirements.txt`, so
  `task start` reinstalls whenever the pin changes. Check with
  `.venv/bin/djlint --version`.
- **With dotrun**, `.venv` is built inside the container and your editor cannot
  run it, so your global djLint is what formats your templates.

Keep any global djLint on **1.41.0 or later**. Older versions flatten the
contents of multiline jinja macro calls and then report the file as correctly
formatted, so the damage is silent:

``` bash
python -m pip install -U djlint
```

A global install is still worth having, since some of our other repos do not pin
djLint at all. It only needs to stay off the old versions.

Note that `.djlintrc` is read from the project directory by whichever `djlint`
runs, so config changes reach your editor even when the pin does not. Options
that need a recent djLint, such as `ignore_blocks`, will be read by an old one
and applied incorrectly.

#### Macro formatting

`.djlintrc` sets `ignore_blocks: macro` so djLint leaves the body of a
`{% macro %}` at column 0, which is the style our macro files use. The trade-off
is that reformatting a macro file also pulls its parameters back to column 0:

``` jinja
{% macro vf_highlighted_cta(     {% macro vf_highlighted_cta(
  cta_text                  ->   cta_text
) -%}                            ) -%}
```

Without the option djLint indents the closing `) -%}` and the whole macro body
instead, which is worse. Both settings are stable, neither reproduces the hand
formatting currently in the files, so expect a small diff either way when you
reformat one.

### Configuring editors

These are instructions for setting up various editors to use the above tools:

***VSCode***
Install the following extensions:
- [Python](https://marketplace.visualstudio.com/items?itemName=ms-python.python)
- [eslint](https://marketplace.visualstudio.com/items?itemName=dbaeumer.vscode-eslint)
- [EditorConfig](https://marketplace.visualstudio.com/items?itemName=EditorConfig.EditorConfig)
- [stylelint](https://marketplace.visualstudio.com/items?itemName=stylelint.vscode-stylelint)
- [Prettier](https://marketplace.visualstudio.com/items?itemName=esbenp.prettier-vscode)
- [djLint](https://marketplace.visualstudio.com/items?itemName=monosans.djlint)

Then tweak some settings by opening your JSON settings (CTRL+Shift+P, type "Settings", click "Open settings (JSON)"), and adding the following rules:

``` json
{
    "python.linting.pylintEnabled": false,
    "python.linting.flake8Enabled": true,
    "python.linting.enabled": true,
    "python.formatting.provider": "black",
    "python.formatting.blackArgs": [
        "--line-length",
        "79"
    ],
    "editor.formatOnSave": true,
    "[html][jinja-html][jinja]": {
        "editor.formatOnSave": false,
        "editor.defaultFormatter": "monosans.djlint"
    },
    "html.format.wrapLineLength": 0,
    "html.format.wrapAttributes": "aligned-multiple",
    "html.format.indentHandlebars": true,
    "html.format.preserveNewLines": false,
}
```

***Atom***
Install the following plugins:
- [linter](https://atom.io/packages/linter) (needed for all linting)
- [linter-flake8](https://github.com/AtomLinter/linter-flake8)
- [linter-eslint](https://atom.io/packages/linter-eslint)
- [linter-sass-lint](https://atom.io/packages/linter-sass-lint)
- [linter-stylelint](https://atom.io/packages/linter-stylelint)
- [python-black](https://atom.io/packages/python-black)
- [prettier-atom](https://atom.io/packages/prettier-atom)

Configure the `python-black` plugin to add the `--line-length 79` option.

***Sublime***
Install the following plugins:
- [sublack](https://packagecontrol.io/packages/sublack)
- [Python Flake8 Lint](https://packagecontrol.io/packages/Python%20Flake8%20Lint)
- [ESLint](https://packagecontrol.io/packages/ESLint)
- [JsPrettier](https://packagecontrol.io/packages/JsPrettier)
- [djLint](https://packagecontrol.io/packages/SublimeLinter-contrib-djlint)

***PyCharm***
Make sure you have the [File Watcher](https://plugins.jetbrains.com/plugin/7177-file-watchers) plugin installed.
___

Configure **Black**

Go to  `Preferences or Settings -> Tools -> File Watchers`  and click  `+`  to add a new watcher:
* Name: **Black**
* File type: **Python**
* Scope: **Project Files**
* Program: run `which black` to find out
* Arguments:  ` --line-length 79 $FilePath$`
* Output paths to refresh:  `$FilePath$`
* Working directory:  `$ProjectFileDir$`

Source: https://black.readthedocs.io/en/stable/editor_integration.html
___
Configure **Flake8**

Go to  `Preferences or Settings -> Tools -> File Watchers`  and click  `+`  to add a new watcher:
* Name: **Flake8**
* File type: **Python**
* Scope: **Project Files**
* Program: run `which flake8` to find out
* Arguments:  `$FilePath$`
* Output paths to refresh:  `$FilePath$`
* Working directory:  `$ProjectFileDir$`

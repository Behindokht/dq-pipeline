# Install dq-pipeline on your computer

No Python, no administrator password and no account needed. It takes about three minutes the first
time. Afterwards you start it with a double-click.

**Only want to look?** Nothing to install: open https://dq-pipeline.streamlit.app, choose
*Try it on an example* and press *Quick check*. (The public demo is for trying it out. For your own
files, install it: then they never leave your computer.)

## Windows

1. Open **PowerShell**: press the Windows key, type `powershell`, and press Enter.
   A window with a blinking cursor opens.
2. Copy this line, paste it into that window (right-click pastes), and press Enter:

   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/Behindokht/dq-pipeline/main/install/windows.ps1 | iex"
   ```

3. Wait. You see a few lines starting with `==>` as it goes. When it is done, your browser opens
   on **Check a file**.
4. Next time: double-click **Data Quality Check** on your Desktop.

## Mac

1. Open **Terminal**: press Cmd + Space, type `terminal`, and press Enter.
2. Copy this line, paste it into the window (Cmd + V), and press Enter:

   ```sh
   curl -LsSf https://raw.githubusercontent.com/Behindokht/dq-pipeline/main/install/mac.sh | sh
   ```

3. Wait. You see a few lines starting with `==>` as it goes. When it is done, your browser opens
   on **Check a file**.
4. Next time: double-click **Data Quality Check** on your Desktop.

(Linux: the Mac line works too; start it with `dqp gui`.)

## While you use it

- A small window with text stays open next to your browser: that is the program running. Keep it
  open while you work; **close it to stop**.
- If the browser did not open by itself, the window shows the address (`http://localhost:8501`):
  copy it into your browser.
- Your files stay on your computer. The page in your browser comes from that small window, not
  from the internet. For sensitive data, `dqp gui --offline` also blocks every connection to the
  internet while it runs.

## What the line does

It runs a short script you can read first:
[windows.ps1](https://github.com/Behindokht/dq-pipeline/blob/main/install/windows.ps1) ·
[mac.sh](https://github.com/Behindokht/dq-pipeline/blob/main/install/mac.sh). The script:

1. installs [uv](https://docs.astral.sh/uv/), a small, widely used program that installs Python
   tools, if it is not there yet; uv keeps its own copy of Python in your user folder, so it does
   not touch a Python you already have
2. installs dq-pipeline from [PyPI](https://pypi.org/project/dq-pipeline/) into your user folder
3. puts **Data Quality Check** on your Desktop
4. makes `dqp` work in a new PowerShell or Terminal window
5. starts it once

Both scripts are tested on a fresh Windows and a fresh Mac on every change
([os-tests](https://github.com/Behindokht/dq-pipeline/actions/workflows/os-tests.yml)).

## Update or remove

- **Update:** run the same line again.
- **Remove:** in PowerShell or Terminal type `uv tool uninstall dq-pipeline`, then delete
  **Data Quality Check** from your Desktop.

## Already use Python?

```bash
pip install "dq-pipeline[gui]"
dqp gui
```

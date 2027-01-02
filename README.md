# AP Intelligence

An invoice-intelligence demo built with Streamlit. It extracts invoice fields,
checks vendors and purchase orders, detects duplicates, reconciles amounts, and
provides a review recommendation. It does not make or record payments.

## 👋 Try the live dashboard

**No installation or GitHub account is needed. Click the button to open the app in your browser:**

<p align="center">
  <a href="https://aaryan-03-asa-case-study---ashit-aryan---ps-1-app-tgohky.streamlit.app/">
    <img src="https://img.shields.io/badge/▶%20OPEN%20LIVE%20DASHBOARD-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white" alt="▶ Open the live Streamlit dashboard" width="440">
  </a>
</p>

[Deploy AP Intelligence to Streamlit Community Cloud](https://share.streamlit.io/deploy?repository=aaryan-03%2FASA-Case-Study---Ashit-Aryan---PS-1&branch=main&mainModule=app.py). The repository must be public or accessible to the deploying Cloud account. Streamlit Cloud installs the Python dependencies from `requirements.txt` and system packages from `packages.txt`. After the first deployment, share the public app URL Cloud provides; viewers do not need access to the owner's GitHub account.

For notebook-based setup and execution, [open Final_Runner.ipynb in Google Colab](https://colab.research.google.com/github/aaryan-03/ASA-Case-Study---Ashit-Aryan---PS-1/blob/main/Final_Runner.ipynb) or open [Final_Runner.ipynb](Final_Runner.ipynb) in Jupyter and run its cells from top to bottom. This installs the Python requirements and launches the app in the notebook environment (and installs Tesseract in Colab). The notebook's local app session is temporary; it does not deploy to Streamlit Community Cloud automatically.

The Codespaces dashboard link below is private and is available only while that Codespace is running:
[Open the Codespaces dashboard](https://sturdy-cod-4jggjwj5rrwphq9j5-8501.app.github.dev/).

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://github.com/codespaces/new?repo=aaryan-03/ASA-Case-Study---Ashit-Aryan---PS-1&ref=main)

Select **Create codespace**. The first launch builds the development
environment, installs Python and system dependencies (including Tesseract),
installs the requirements and GitHub Copilot CLI, and starts the dashboard.
This initial setup can take several minutes. The dashboard opens automatically
when the forwarded port is ready; otherwise, open port `8501` from the
Codespaces **Ports** tab.

On later visits, reopen the existing Codespace rather than creating another
one. Its installed dependencies remain available while it is retained, and
the app starts when the Codespace starts. GitHub Codespaces may stop inactive
environments, and deleting or rebuilding one requires setup again.

Each Codespace and its forwarded dashboard port are private to its owner by
default. The button starts a Codespace; it is not a permanent public dashboard
URL. Users need GitHub Codespaces access and available usage in their account
or organization.

## AI extraction

The app's existing providers work as follows:

- With `EXTRACTOR = "auto"` (the default), a configured Gemini key is preferred,
  then Anthropic, then the installed GitHub Copilot CLI. If no provider is
  available, it uses the offline parser.
- If an AI provider fails or times out, extraction falls back to local rules.
  The fallback handles flattened invoice tables and printed invoice-level GST
  rates when line rows omit rates; mixed or ambiguous tax rates remain subject
  to manual review.
- Google AI Studio's Gemini API is already supported. Create an API key in
  [Google AI Studio](https://aistudio.google.com/app/apikey). For the deployed
  Streamlit Community Cloud app, open the app's **Settings → Secrets** and add:

  ```toml
  GEMINI_API_KEY = "your-Google-AI-Studio-key"
  ```

  Save the settings and reload the app. Do not commit the key to this repository
  or add it as a GitHub Actions secret. In the dashboard sidebar, choose
  **Google Gemini** under **Extraction method**, or leave `auto` selected to
  use Gemini when its key is configured. The sidebar reports whether the key
  was found; an extraction result marked `offline rules (AI fallback)` means
  the Gemini request failed and the review summary contains the failure class
  or HTTP status.
- If running in GitHub Codespaces instead, add the key as a Codespaces secret
  named `GEMINI_API_KEY`, grant it access to this repository, and rebuild the
  Codespace so the app receives it. Do not use Codespaces secrets as a
  substitute for the Streamlit Community Cloud app's own **Settings → Secrets**.
- The AI Studio API's free usage, model availability, and quotas depend on
  Google's current eligibility and usage policies; free access is not
  guaranteed for every account or use. The invoice PDF and extracted text are
  sent to Gemini for extraction. Do not send sensitive documents unless
  permitted by your organization's data policies.
- The first time you use Copilot in a Codespace, sign in to the Copilot CLI if
  it prompts you, using a GitHub account with Copilot access. The CLI runs in
  the Codespace; it does not use a visitor's browser sign-in automatically.
- To use an API provider instead, configure its key as a Codespaces secret or
  environment variable (`GEMINI_API_KEY` or `ANTHROPIC_API_KEY`). Never commit
  real keys to GitHub. Optional model names are `GEMINI_MODEL` and
  `ANTHROPIC_MODEL`; see [.env.example](.env.example) for the supported settings.

## Demo and data notes

This is a demo, not a production invoice system. Each Codespace has its own
local SQLite database; its data can be lost if the Codespace is deleted or
rebuilt. Do not upload real or sensitive invoices.

Invoice currency detection uses Babel's ISO 4217 metadata, explicit codes and
names, amount-attached symbols, and supplier-country context for ambiguous
symbols. The ISO code, source symbol, detection method, confidence, evidence,
and original total text are retained. Confidence values are evidence tiers,
not statistically calibrated probabilities. Missing, ambiguous, or conflicting
currencies are held for review and displayed from their original text; there is
no INR fallback or currency conversion.

Purchase-order and duplicate amount comparisons require matching, resolved
currency codes. Dashboard and export totals are grouped by currency, while
unresolved values are omitted. Existing legacy invoices with a stored INR
default are not relabeled; demo seed POs and history are explicitly identified
as INR. Tax checks use the demo's India/GST rules and are not a substitute for
jurisdiction-specific tax validation on international invoices.

## Run locally

For development, install the packages in `requirements.txt`, install the
Tesseract OCR executable (see [OCR setup](docs/OCR_SETUP.md)), then run:

```bash
python -m streamlit run app.py
```

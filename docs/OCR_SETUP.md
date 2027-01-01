# Offline invoice OCR setup

The offline extractor uses PyMuPDF for text-based PDFs. Image-only pages require
both the Python `pytesseract` package and the Tesseract OCR executable. Installing
the Python package alone does not install Tesseract.

## Install Tesseract

- **Ubuntu / Debian:** `sudo apt install tesseract-ocr`
- **macOS with Homebrew:** `brew install tesseract`
- **Windows:** install the Tesseract OCR application, then set `TESSERACT_CMD` to
  the full path of `tesseract.exe` if it is not on `PATH`.

The Python package is already listed in `requirements.txt`. The OCR executable
must be installed on the machine or container that runs Streamlit; a local
installation on a developer machine does not make OCR available on a hosted
deployment.

## Verify OCR availability

Run `tesseract --version` in the same environment that launches Streamlit. If
Tesseract is not on `PATH`, configure `TESSERACT_CMD` to its executable path.
Then run the application and process a scanned PDF. The processing monitor
should report OCR, and the invoice investigation screen should show extracted
fields and the OCR confidence. If OCR is unavailable, image-only pages are held
for review rather than treated as successfully extracted.

The parser tests mock the OCR response to remain offline and deterministic. They
verify that OCR text is passed through the same offline field parser; validating
recognition quality on real scans still requires Tesseract on the target host.

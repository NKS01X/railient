"""Cognito classic rejects the entire stylesheet for one unsupported selector."""
import re
from pathlib import Path


def test_hosted_ui_selectors():
    # https://docs.aws.amazon.com/cognito/latest/developerguide/hosted-ui-classic-branding.html
    allowed = {
        ".background-customizable", ".banner-customizable", ".errorMessage-customizable",
        ".idpButton-customizable", ".idpButton-customizable:hover", ".idpDescription-customizable",
        ".inputField-customizable", ".inputField-customizable:focus", ".label-customizable",
        ".legalText-customizable", ".logo-customizable", ".notValid-customizable",
        ".redirect-customizable", ".socialButton-customizable", ".submitButton-customizable",
        ".submitButton-customizable:hover", ".textDescription-customizable", ".valid-customizable",
    }
    css = (Path(__file__).resolve().parents[1] / "infra/cognito-ui.css").read_text()
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    selectors = {s.strip() for s in re.findall(r"([^{}]+)\{", css)}
    assert selectors and not selectors - allowed, selectors - allowed

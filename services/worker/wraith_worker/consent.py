"""Dismiss common cookie walls and consent banners before rendering."""
from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

CONSENT_SELECTORS = (
    "#onetrust-accept-btn-handler",
    "#onetrust-consent-sdk button.onetrust-close-btn-handler",
    "#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll",
    "#CybotCookiebotDialogBodyButtonAccept",
    "#didomi-notice-agree-button",
    ".qc-cmp2-summary-buttons button[mode='primary']",
    "#truste-consent-button",
    "[data-testid='cookie-confirm-button']",
    "button[aria-label='Accept cookies']",
    "button[aria-label='Allow all cookies']",
    ".cookie-consent button.accept",
    ".cookie-banner button.accept",
    "#cookie-accept",
    "#accept-cookies",
    ".cc-btn.cc-allow",
)

_ACCEPT_TEXT = re.compile(
    r"^\s*(accept(\s+all)?(\s+cookies)?|allow(\s+all)?(\s+cookies)?|i agree|agree|ok(ay)?|got it|"
    r"akkoord|accepteren|alles accepteren|alle cookies( accepteren)?|accepter(\s+tout)?|tout accepter|alle akzeptieren|"
    r"zustimmen|aceptar|accetta|accept all cookies|allow all)\s*$",
    re.IGNORECASE,
)

_CLICK_CONSENT_JS = r"""
() => {
  const acceptText = /^\s*(accept(\s+all)?(\s+cookies)?|allow(\s+all)?(\s+cookies)?|i agree|agree|ok(ay)?|got it|akkoord|accepteren|alles accepteren|alle cookies( accepteren)?|accepter(\s+tout)?|tout accepter|alle akzeptieren|zustimmen|aceptar|accetta|accept all cookies|allow all)\s*$/i;
  const containers = document.querySelectorAll(
    '[id*="cookie" i],[class*="cookie" i],[id*="consent" i],[class*="consent" i],[id*="gdpr" i],[class*="gdpr" i],[aria-label*="cookie" i],[aria-label*="consent" i]'
  );
  for (const root of containers) {
    const buttons = root.querySelectorAll('button,[role="button"],a[role="button"],input[type="button"],input[type="submit"]');
    for (const el of buttons) {
      const style = window.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden') continue;
      const label = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim();
      if (acceptText.test(label)) {
        el.click();
        return true;
      }
    }
  }
  return false;
}
"""


def dismiss_consent(page: Any) -> bool:
    """Try to accept/dismiss a visible cookie banner. Never raises."""
    for selector in CONSENT_SELECTORS:
        try:
            locator = page.locator(selector).first
            if locator.is_visible(timeout=250):
                locator.click(timeout=1000)
                page.wait_for_timeout(250)
                return True
        except Exception:
            continue
    try:
        if page.evaluate(_CLICK_CONSENT_JS):
            page.wait_for_timeout(250)
            return True
    except Exception:
        logger.debug("Consent banner dismissal failed", exc_info=True)
    return False

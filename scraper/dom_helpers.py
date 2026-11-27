"""DOM inspection scripts and Selenium element interaction helpers for WinGo scraper."""

LOGIN_ELEMENTS_SCRIPT = r"""
const isVisible = (el) => {
    if (!el || el.nodeType !== 1) return false;
    const style = window.getComputedStyle(el);
    if (
        style.display === 'none' ||
        style.visibility === 'hidden' ||
        parseFloat(style.opacity) === 0
    ) {
        return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
};

const inputs = Array.from(document.querySelectorAll('input')).filter(isVisible);
const passwordInput = inputs.find((el) => (el.type || '').toLowerCase() === 'password');
if (!passwordInput) return null;

const nonPasswordInputs = inputs.filter((el) => {
    const type = (el.type || 'text').toLowerCase();
    return !['password', 'hidden', 'checkbox', 'radio', 'submit', 'button', 'file'].includes(type);
});

const phonePattern = /phone|mobile|tel|account|user|number|手机|账号/i;
let phoneInput = nonPasswordInputs.find((el) => {
    const type = (el.type || '').toLowerCase();
    const meta = `${el.name || ''} ${el.id || ''} ${el.placeholder || ''} ${el.getAttribute('aria-label') || ''}`;
    return type === 'tel' || phonePattern.test(meta);
});

if (!phoneInput && nonPasswordInputs.length > 0) {
    const pwdTop = passwordInput.getBoundingClientRect().top;
    const aboveInputs = nonPasswordInputs.filter((el) => el.getBoundingClientRect().top <= pwdTop);
    phoneInput = aboveInputs.length > 0 ? aboveInputs[aboveInputs.length - 1] : nonPasswordInputs[0];
}

if (!phoneInput) return null;

const buttonCandidates = Array.from(
    document.querySelectorAll('button, [role="button"], input[type="submit"]')
).filter(isVisible);

const loginButton = buttonCandidates.find((el) => {
    const text = (el.innerText || el.textContent || el.value || '').trim();
    return /\b(log\s*in|sign\s*in|login)\b|登录/i.test(text) && !/register|sign\s*up|forgot|reset/i.test(text);
});

if (!loginButton) return null;

return { phoneInput, passwordInput, loginButton };
"""

POPUP_DETECTION_SCRIPT = r"""
const isVisible = (el) => {
    if (!el || el.nodeType !== 1) return false;
    const style = window.getComputedStyle(el);
    if (
        style.display === 'none' ||
        style.visibility === 'hidden' ||
        parseFloat(style.opacity) === 0
    ) {
        return false;
    }
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    return (
        rect.bottom > 0 &&
        rect.right > 0 &&
        rect.top < window.innerHeight &&
        rect.left < window.innerWidth
    );
};

const getZIndex = (el) => {
    let cur = el;
    let maxZ = 0;
    while (cur && cur !== document.documentElement) {
        const z = parseInt(window.getComputedStyle(cur).zIndex, 10);
        if (!Number.isNaN(z) && z > maxZ) {
            maxZ = z;
        }
        cur = cur.parentElement;
    }
    return maxZ;
};

const isLoadingElement = (el) => {
    const classAndId = `${typeof el.className === 'string' ? el.className : ''} ${el.id || ''}`;
    return /(ar-loading-view|loading-wrapper|van-loading|van-toast|loading-view|spinner|skeleton)/i.test(classAndId);
};

const hasVisibleLoader = Array.from(document.querySelectorAll('body *')).some(
    (el) => isLoadingElement(el) && isVisible(el)
);

const isPopupCandidate = (el) => {
    if (!isVisible(el)) return false;
    if (el === document.body || el === document.documentElement || el.id === 'app') {
        return false;
    }
    if (isLoadingElement(el)) {
        return false;
    }

    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    const role = (el.getAttribute('role') || '').toLowerCase();
    const ariaModal = (el.getAttribute('aria-modal') || '').toLowerCase();
    const classAndId = `${typeof el.className === 'string' ? el.className : ''} ${el.id || ''}`;

    const isSemanticDialog =
        (el.tagName === 'DIALOG' && el.hasAttribute('open')) ||
        role === 'dialog' ||
        role === 'alertdialog' ||
        ariaModal === 'true';

    const hasPopupClass =
        /(modal|dialog|popup|pop-up|overlay|backdrop|van-dialog|van-popup|van-overlay|el-dialog|ant-modal|swal|notice-pop)/i.test(
            classAndId
        );

    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const zIndex = getZIndex(el);
    const isFullOverlay = rect.width >= vw * 0.65 && rect.height >= vh * 0.65;
    const isThinEdgeBar = rect.height < 90 && rect.width > vw * 0.8;
    const isFloatingBox =
        (style.position === 'fixed' || (style.position === 'absolute' && zIndex >= 50)) &&
        zIndex >= 10 &&
        !isThinEdgeBar &&
        (isFullOverlay || (rect.width >= 160 && rect.height >= 100));

    if (isSemanticDialog) return true;
    if (hasPopupClass && (isFullOverlay || (rect.width >= 120 && rect.height >= 80))) return true;
    if (isFloatingBox) return true;

    return false;
};

const candidates = Array.from(document.querySelectorAll('body *')).filter(isPopupCandidate);
if (candidates.length === 0) {
    return { isLoading: hasVisibleLoader, popup: null, closeCandidates: [] };
}

candidates.sort((a, b) => {
    const za = getZIndex(a);
    const zb = getZIndex(b);
    if (zb !== za) return zb - za;

    const ra = a.getBoundingClientRect();
    const rb = b.getBoundingClientRect();
    const areaA = ra.width * ra.height;
    const areaB = rb.width * rb.height;
    // Prefer the specific dialog box over its full-screen backdrop at the same z-index
    return areaA - areaB;
});

const popup = candidates[0];
const popupRect = popup.getBoundingClientRect();
const popupArea = popupRect.width * popupRect.height;

// Include parent fixed/overlay wrapper if the close button sits beside the dialog card
const searchRoots = [popup];
if (
    popup.parentElement &&
    popup.parentElement !== document.body &&
    popup.parentElement.id !== 'app' &&
    isPopupCandidate(popup.parentElement)
) {
    searchRoots.push(popup.parentElement);
}

const seen = new Set();
const elementsToCheck = [];
for (const root of searchRoots) {
    for (const el of root.querySelectorAll('*')) {
        if (!seen.has(el) && isVisible(el)) {
            seen.add(el);
            elementsToCheck.push(el);
        }
    }
}

const scoredButtons = [];
for (const el of elementsToCheck) {
    const rect = el.getBoundingClientRect();
    const area = rect.width * rect.height;
    if (rect.width < 10 || rect.height < 10) continue;
    if (area > popupArea * 0.85) continue;

    const style = window.getComputedStyle(el);
    const tag = el.tagName.toUpperCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    const attrs = [
        el.getAttribute('aria-label') || '',
        el.getAttribute('title') || '',
        el.getAttribute('alt') || '',
        el.getAttribute('data-action') || '',
        el.getAttribute('name') || '',
    ].join(' ');
    const classAndId = `${typeof el.className === 'string' ? el.className : ''} ${el.id || ''}`;
    const rawText = (el.innerText || el.textContent || '').trim();
    const text = rawText.length <= 24 ? rawText : '';
    const lowerText = text.toLowerCase();

    let score = 0;

    if (/\b(close|dismiss|cancel|shut)\b|关闭|取消/i.test(attrs)) {
        score += 100;
    }
    if (/(close|dismiss|cancel|van-icon-cross|icon-cross|icon-close|cha|shut)/i.test(classAndId)) {
        score += 80;
    }
    if (/(van-dialog__confirm|confirm-btn|btn-confirm|dialog-confirm)/i.test(classAndId)) {
        score += 65;
    }
    if (/(submit|login|register|deposit|recharge|claim|detail)/i.test(classAndId)) {
        score -= 40;
    }

    if (/^[×✕✖✗✘x]$/i.test(text)) {
        score += 95;
    } else if (/^(close|cancel|dismiss|skip|later|no thanks|关闭|取消|我知道了|知道了|暂不)$/i.test(lowerText)) {
        score += 85;
    } else if (/^(confirm|ok|got it|i know|agree|确定|确认|好的)$/i.test(lowerText)) {
        score += 75;
    }

    const isSmallControl = rect.width <= 76 && rect.height <= 76;
    const hasIcon =
        tag === 'SVG' ||
        tag === 'IMG' ||
        tag === 'I' ||
        el.querySelector('svg, img, i') !== null;
    const isClickable =
        tag === 'BUTTON' ||
        tag === 'A' ||
        role === 'button' ||
        style.cursor === 'pointer';

    if (isSmallControl && (hasIcon || isClickable)) {
        score += 20;

        const nearTopRight =
            rect.right >= popupRect.right - 95 &&
            rect.top <= popupRect.top + 95;
        const centeredNearBottom =
            Math.abs((rect.left + rect.width / 2) - (popupRect.left + popupRect.width / 2)) <= 55 &&
            rect.bottom >= popupRect.bottom - 75 &&
            rect.top <= popupRect.bottom + 95;

        if (nearTopRight || centeredNearBottom) {
            score += 45;
        }
    }

    if (score > 0 && (score >= 30 || isClickable || hasIcon)) {
        const specificityBonus = (tag === 'BUTTON' || tag === 'I' || tag === 'SVG') ? 5 : 0;
        scoredButtons.push({ el, score: score + specificityBonus, area });
    }
}

scoredButtons.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    return a.area - b.area;
});

return {
    isLoading: hasVisibleLoader,
    popup,
    closeCandidates: scoredButtons.slice(0, 5).map((item) => item.el),
    popupTag: popup.tagName,
    popupClass: typeof popup.className === 'string' ? popup.className : '',
};
"""

WINGO_BUTTON_SCRIPT = r"""
const isVisible = (el) => {
    if (!el || el.nodeType !== 1) return false;
    const style = window.getComputedStyle(el);
    if (
        style.display === 'none' ||
        style.visibility === 'hidden' ||
        parseFloat(style.opacity) === 0
    ) {
        return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
};

const vw = window.innerWidth;
const vh = window.innerHeight;
const candidates = [];

for (const el of document.querySelectorAll('body *')) {
    if (!isVisible(el)) continue;
    if (el === document.body || el === document.documentElement || el.id === 'app') continue;

    const rect = el.getBoundingClientRect();
    if (rect.width > vw * 0.75 || rect.height > vh * 0.5) continue;

    const text = (el.innerText || el.textContent || '').trim();
    const classAndId = `${typeof el.className === 'string' ? el.className : ''} ${el.id || ''}`;
    const imgMatch =
        el.tagName === 'IMG' &&
        /wingo|win[-_\s]?go/i.test(`${el.getAttribute('alt') || ''} ${el.getAttribute('src') || ''}`);
    const textMatch = /\bwin\s*go\b/i.test(text);
    const attrMatch = /wingo|win[-_]?go/i.test(classAndId);

    if (!textMatch && !imgMatch && !attrMatch) continue;

    let score = 0;
    if (/^win\s*go$/i.test(text)) {
        score += 100;
    } else if (textMatch && text.length <= 30) {
        score += 80;
    } else if (textMatch) {
        score += 40;
    }
    if (imgMatch) score += 70;
    if (attrMatch) score += 60;

    const style = window.getComputedStyle(el);
    const tag = el.tagName.toUpperCase();
    if (tag === 'BUTTON' || tag === 'A' || el.getAttribute('role') === 'button' || style.cursor === 'pointer') {
        score += 20;
    }

    const area = rect.width * rect.height;
    candidates.push({ el, score, area, textLen: text.length });
}

if (candidates.length === 0) {
    return null;
}

candidates.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    if (a.textLen !== b.textLen) return a.textLen - b.textLen;
    return a.area - b.area;
});

return candidates[0].el;
"""

CLOCK_READ_SCRIPT = r"""
const isVisible = (el) => {
    if (!el || el.nodeType !== 1) return false;
    const style = window.getComputedStyle(el);
    if (
        style.display === 'none' ||
        style.visibility === 'hidden' ||
        parseFloat(style.opacity) === 0
    ) {
        return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
};

const directClock = document.querySelector('.TimeLeft__C-time');
if (directClock && isVisible(directClock)) {
    const compact = (directClock.innerText || directClock.textContent || '').replace(/\s+/g, '');
    if (/^\d{2}:\d{2}$/.test(compact)) {
        return compact;
    }
}

const matches = [];
for (const el of document.querySelectorAll('body *')) {
    if (!isVisible(el)) continue;
    if (el.closest('.history, .record')) continue;

    const compact = (el.innerText || el.textContent || '').replace(/\s+/g, '');
    if (!/^\d{2}:\d{2}$/.test(compact)) continue;

    const rect = el.getBoundingClientRect();
    matches.push({ el, text: compact, area: rect.width * rect.height });
}

if (matches.length === 0) return null;
matches.sort((a, b) => a.area - b.area);
return matches[0].text;
"""

READ_HISTORY_ROWS_SCRIPT = r"""
const body = document.querySelector('.history .record-body') || document.querySelector('.record-body');
if (!body) return [];

const rows = body.querySelectorAll('.van-row');
const records = [];
for (const row of rows) {
    const periodEl = row.querySelector('.van-col--10') || row.children[0];
    const numberEl =
        row.querySelector('.record-body-num') ||
        row.querySelector('.numcenter > div') ||
        (row.children[1] && row.children[1].querySelector('div'));
    if (!periodEl || !numberEl) continue;

    const period = (periodEl.innerText || periodEl.textContent || '').trim();
    const number = (numberEl.innerText || numberEl.textContent || '').trim();
    if (!period || !number) continue;

    records.push({ period, number });
}
return records;
"""


def click_element(driver, element):
    """Click an element normally, falling back to a JS click if intercepted."""
    try:
        element.click()
        return True
    except Exception:
        try:
            driver.execute_script("arguments[0].click();", element)
            return True
        except Exception:
            return False


def is_element_still_visible(driver, element):
    """Return True if the element is still attached to the DOM and visible."""
    try:
        return bool(
            driver.execute_script(
                """
                const el = arguments[0];
                if (!el || !document.contains(el)) return false;
                const style = window.getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) return false;
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
                """,
                element,
            )
        )
    except Exception:
        return False

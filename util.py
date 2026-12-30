from enum import Enum

css = """
.positive-pnl {
    color: green !important;
    font-weight: bold;
}
.positive-bg {
    background-color: green !important;
    font-weight: bold;
}
.negative-bg {
    background-color: red !important;
    font-weight: bold;
}
.negative-pnl {
    color: red !important;
    font-weight: bold;
}
/* Reserve space for short tables. Gradio's inner table handles both scroll axes. */
.dataframe-fix-small .table-wrap {
    min-height: 150px;
    max-height: 150px;
}
.dataframe-fix .table-wrap {
    min-height: 200px;
    max-height: 200px;
}
:is(.dataframe-fix-small, .dataframe-fix) table.table::-webkit-scrollbar {
    width: 10px;
    height: 10px;
}
:is(.dataframe-fix-small, .dataframe-fix) table.table::-webkit-scrollbar-thumb {
    background: #82828e;
    border: 2px solid transparent;
    background-clip: padding-box;
    border-radius: 8px;
}
footer{display:none !important}
.trader-title {
    text-align: center;
    font-size: 34px;
    line-height: 1.3;
}
.trader-title > span {
    font-size: 24px;
    color: #ccc;
}
.trader-trait {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    white-space: nowrap;
}
.trader-trait .strategy-info {
    display: inline-grid;
    place-items: center;
    width: 24px;
    height: 24px;
    border-radius: 50%;
    border: 1.5px solid currentColor;
    color: #7dd3fc;
    font: bold 16px/1 Georgia, serif;
    cursor: pointer;
}
.strategy-info:hover, .strategy-info:focus-visible {
    background: #7dd3fc;
    color: #0c2234;
}
.strategy-info:focus-visible, .strategy-panel:focus-visible {
    outline: 2px solid #7dd3fc;
    outline-offset: 2px;
}
.trader-trait .strategy-panel {
    position: fixed;
    inset: auto;
    margin: 0;
    box-sizing: border-box;
    width: min(340px, 100vw - 24px);
    max-height: min(216px, 40dvh);
    overflow-y: auto;
    overscroll-behavior: contain;
    padding: 16px;
    border: 1px solid #42536b;
    border-radius: 12px;
    background: #172234;
    box-shadow: 0 12px 32px #0006;
    font-size: 15px;
    line-height: 1.55;
    color: #e2e8f0;
    white-space: normal;
    overflow-wrap: anywhere;
    text-align: left;
}
.strategy-panel strong {
    display: block;
    margin-bottom: 6px;
    color: #7dd3fc;
}

"""


js = """
function refresh() {
    const url = new URL(window.location);

    if (url.searchParams.get('__theme') !== 'dark') {
        url.searchParams.set('__theme', 'dark');
        window.location.href = url.href;
        return;
    }

    // Native popovers handle tap, keyboard activation, outside clicks and Escape.
    const root = document.querySelector('gradio-app')?.shadowRoot || document;
    root.addEventListener('toggle', (event) => {
        const panel = event.target;
        if (!panel.matches?.('.strategy-panel') || event.newState !== 'open') return;
        const icon = panel.previousElementSibling.getBoundingClientRect();
        const left = icon.right - panel.offsetWidth;
        panel.style.left = Math.max(12, Math.min(left, innerWidth - panel.offsetWidth - 12)) + 'px';
        panel.style.top = (icon.bottom + panel.offsetHeight + 12 <= innerHeight
            ? icon.bottom : Math.max(12, icon.top - panel.offsetHeight)) + 'px';
    }, true);

    root.addEventListener('pointerenter', (event) => {
        if (event.pointerType === 'mouse' && event.target.matches?.('.strategy-info')) {
            event.target.popoverTargetElement.showPopover();
        }
    }, true);
    root.addEventListener('pointerleave', (event) => {
        if (event.pointerType !== 'mouse' || !event.target.matches?.('.trader-trait')) return;
        const panel = event.target.querySelector('.strategy-panel');
        setTimeout(() => {
            if (!panel.matches(':hover, :focus-within')) panel.hidePopover();
        }, 180);
    }, true);
}
"""

class Color(Enum):
    RED = "#dd0000"
    GREEN = "#00dd00"
    YELLOW = "#dddd00"
    BLUE = "#0000ee"
    MAGENTA = "#aa00dd"
    CYAN = "#00dddd"
    WHITE = "#87CEEB"

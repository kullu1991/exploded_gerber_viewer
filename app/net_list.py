"""Left-panel net list for the Copper Nets tab.

One row per named net: a status dot (green connected, orange open, red
shorted), the name, and how many layers / pieces it spans. Problems sort to
the top. Clicking a row highlights that net in the copper panels; clicking
copper selects its row here.
"""

from typing import Dict, List, Optional

from PyQt6.QtCore import Qt, QRect, QSize, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QFont
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QStyledItemDelegate, QStyle, QPushButton,
)

from . import theme

_STATUS_COLOR = {
    "short": QColor("#e5484d"),
    "open": QColor("#f0a030"),
    "ok": QColor("#3fb76c"),
}
_STATUS_ORDER = {"short": 0, "open": 1, "ok": 2}
_STATUS_TEXT = {
    "short": "SHORT: copper joins this net to another",
    "open": "OPEN: net split into unconnected pieces",
    "ok": "Connected: one piece",
}

_ROLE_NET = Qt.ItemDataRole.UserRole
_ROLE_STATUS = Qt.ItemDataRole.UserRole + 1
_ROLE_DETAIL = Qt.ItemDataRole.UserRole + 2


class _NetDelegate(QStyledItemDelegate):
    """Dot · name · right-aligned detail, in one compact row."""

    ROW_H = 26

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), self.ROW_H)

    def paint(self, p: QPainter, option, index):
        p.save()
        r = option.rect
        if option.state & QStyle.StateFlag.State_Selected:
            p.fillRect(r, QColor(theme.ACCENT_DIM))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            p.fillRect(r, QColor(theme.BG_HOVER))

        status = index.data(_ROLE_STATUS) or "ok"
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_STATUS_COLOR[status])
        cy = r.center().y()
        p.drawEllipse(r.left() + 10, cy - 4, 8, 8)

        detail = index.data(_ROLE_DETAIL) or ""
        f = QFont(option.font)
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1))
        p.setFont(f)
        fm = p.fontMetrics()
        dw = fm.horizontalAdvance(detail) + 10
        p.setPen(QColor(theme.TEXT_FAINT if status == "ok" else _STATUS_COLOR[status]))
        p.drawText(QRect(r.right() - dw, r.top(), dw - 6, r.height()),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, detail)

        p.setFont(option.font)
        fm = p.fontMetrics()
        name_rect = QRect(r.left() + 26, r.top(), r.width() - 26 - dw - 4, r.height())
        name = fm.elidedText(index.data(_ROLE_NET) or "", Qt.TextElideMode.ElideMiddle,
                             name_rect.width())
        sel = bool(option.state & QStyle.StateFlag.State_Selected)
        p.setPen(QColor("#ffffff" if sel else theme.TEXT))
        p.drawText(name_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
        p.restore()


class NetListPanel(QWidget):
    net_clicked = pyqtSignal(str)          # highlight this net
    net_activated = pyqtSignal(str)        # double-click: highlight + zoom

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidePanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(220)
        self._res = None
        self._rows: Dict[str, QListWidgetItem] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QWidget()
        header.setObjectName("panelHeader")
        header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 8, 10, 8)
        hl.setSpacing(4)
        title = QLabel("NETS")
        title.setObjectName("panelTitle")
        self._count = QLabel("")
        self._count.setObjectName("panelCount")
        self._issues_btn = QPushButton("Issues")
        self._issues_btn.setObjectName("small")
        self._issues_btn.setCheckable(True)
        self._issues_btn.setToolTip("Show only shorted / open nets")
        self._issues_btn.toggled.connect(self._apply_filter)
        hl.addWidget(title)
        hl.addWidget(self._count)
        hl.addStretch()
        hl.addWidget(self._issues_btn)
        layout.addWidget(header)

        body = QVBoxLayout()
        body.setContentsMargins(6, 6, 6, 6)
        body.setSpacing(6)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Filter nets…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._apply_filter)
        body.addWidget(self._search)

        self._list = QListWidget()
        self._list.setObjectName("netList")
        self._list.setItemDelegate(_NetDelegate(self._list))
        self._list.setMouseTracking(True)
        self._list.setUniformItemSizes(True)
        # a short spans two nets: both rows light up together
        self._list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.itemClicked.connect(
            lambda it: self.net_clicked.emit(it.data(_ROLE_NET)))
        self._list.itemActivated.connect(
            lambda it: self.net_activated.emit(it.data(_ROLE_NET)))
        body.addWidget(self._list, 1)

        self._legend = QLabel(
            "<span style='color:#3fb76c'>●</span> connected&nbsp;&nbsp;"
            "<span style='color:#f0a030'>●</span> open&nbsp;&nbsp;"
            "<span style='color:#e5484d'>●</span> short<br>"
            "Click to highlight · double-click to zoom")
        self._legend.setObjectName("hint")
        self._legend.setWordWrap(True)
        body.addWidget(self._legend)

        self._empty = QLabel("")
        self._empty.setObjectName("hint")
        self._empty.setWordWrap(True)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.addWidget(self._empty)
        layout.addLayout(body, 1)
        self.set_result(None)

    # ── data ─────────────────────────────────

    def set_result(self, res):
        self._res = res
        self._list.clear()
        self._rows.clear()
        if res is None:
            self._count.setText("")
            self._show_empty("Open the Copper Nets tab of a board to list its nets.")
            return
        if not res.net_components:
            self._count.setText("")
            self._show_empty("These Gerbers carry no net names.\n"
                             "Click copper in the panels to trace a connection.")
            return
        short_nets = {n for cid in res.shorts for n in res.components[cid].nets}
        rows = []
        for net, cids in res.net_components.items():
            status = ("short" if net in short_nets
                      else "open" if net in res.opens else "ok")
            layers = set()
            for cid in cids:
                layers |= res.components[cid].layers
            detail = (f"{len(cids)} pieces" if status == "open"
                      else f"{len(layers)} layer{'s' if len(layers) != 1 else ''}")
            rows.append((_STATUS_ORDER[status], net.lower(), net, status, detail, layers))
        rows.sort()
        for _, _, net, status, detail, layers in rows:
            it = QListWidgetItem()
            it.setData(_ROLE_NET, net)
            it.setData(_ROLE_STATUS, status)
            it.setData(_ROLE_DETAIL, detail)
            names = ", ".join(res.layers[i].name for i in sorted(layers))
            it.setToolTip(f"{net}\n{_STATUS_TEXT[status]}\nLayers: {names}")
            self._list.addItem(it)
            self._rows[net] = it
        n_bad = sum(1 for r in rows if r[3] != "ok")
        self._count.setText(f"{len(rows)}" + (f"  ·  {n_bad} issue{'s' if n_bad != 1 else ''}"
                                              if n_bad else ""))
        self._list.show()
        self._legend.show()
        self._search.show()
        self._issues_btn.setEnabled(n_bad > 0)
        self._empty.hide()
        self._apply_filter()

    def _show_empty(self, text: str):
        self._list.hide()
        self._legend.hide()
        self._search.hide()
        self._issues_btn.setEnabled(False)
        self._empty.setText(text)
        self._empty.show()

    def _apply_filter(self, *_):
        text = self._search.text().strip().lower()
        only_issues = self._issues_btn.isChecked()
        for net, it in self._rows.items():
            hide = (text and text not in net.lower()) or (
                only_issues and it.data(_ROLE_STATUS) == "ok")
            it.setHidden(bool(hide))

    # ── selection sync (copper view → list) ──

    def show_selection(self, info: Optional[dict]):
        self._list.blockSignals(True)
        try:
            self._list.clearSelection()
            nets: List[str] = list(info.get("nets", [])) if info else []
            first = None
            for net in nets:
                it = self._rows.get(net)
                if it is not None:
                    it.setSelected(True)
                    first = first or it
            if first is not None:
                self._list.scrollToItem(first)
        finally:
            self._list.blockSignals(False)

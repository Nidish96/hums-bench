"""Helpers to build editors from :class:`~hums.core.registry.Param` schemas."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QSpinBox, QWidget)

from hums.core.registry import Param


class OptionalFloat(QWidget):
    """Checkbox + spin box: value or None (for disabled thresholds)."""

    def __init__(self, value: Optional[float] = None, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.cb = QCheckBox()
        self.sp = QDoubleSpinBox()
        self.sp.setRange(-1e12, 1e12)
        self.sp.setDecimals(4)
        self.sp.setMinimumWidth(130)
        lay.addWidget(self.cb)
        lay.addWidget(self.sp, 1)
        self.cb.toggled.connect(self.sp.setEnabled)
        self.set(value)

    def set(self, v):
        self.cb.setChecked(v is not None)
        self.sp.setEnabled(v is not None)
        if v is not None:
            self.sp.setValue(float(v))

    def value(self):
        return self.sp.value() if self.cb.isChecked() else None


class ParamForm(QWidget):
    def __init__(self, params: List[Param], values: Dict[str, Any], parent=None,
                 refs: Optional[Dict[str, List[str]]] = None):
        """refs: names offered for ``ref:<kind>`` parameters, e.g. {"bearing": [...], "gear": [...]}"""
        super().__init__(parent)
        refs = refs or {}
        self.params = params
        self.editors = {}
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setLabelAlignment(Qt.AlignRight)
        if not params:
            l = QLabel("This plug-in has no parameters.")
            l.setProperty("muted", True)
            form.addRow(l)
        for p in params:
            v = values.get(p.name, p.default)
            if p.kind == "bool":
                e = QCheckBox()
                e.setChecked(bool(v))
            elif p.kind == "int":
                e = QSpinBox()
                e.setRange(int(max(p.minimum, -2**31)), int(min(p.maximum, 2**31 - 1)))
                e.setValue(int(v))
            elif p.kind == "choice":
                e = QComboBox()
                e.addItems([str(c) for c in p.choices])
                e.setCurrentText(str(v))
            elif p.kind.startswith("ref:"):
                e = QComboBox()
                e.setEditable(True)
                names = refs.get(p.kind[4:], [])
                e.addItems([""] + names)
                e.setCurrentText(str(v) if v else (names[0] if names else ""))
                if not names:
                    e.setToolTip(f"No {p.kind[4:]}s defined – add them via the subcomponent's Kinematics")
            elif p.kind in ("str", "file"):
                e = QLineEdit(str(v))
                if p.kind == "file":
                    w = QWidget()
                    h = QHBoxLayout(w)
                    h.setContentsMargins(0, 0, 0, 0)
                    h.addWidget(e, 1)
                    b = QPushButton("…")
                    b.setFixedWidth(32)
                    b.clicked.connect(lambda _=False, ed=e: self._browse(ed))
                    h.addWidget(b)
                    self.editors[p.name] = e
                    lab = p.title + (f" [{p.unit}]" if p.unit else "")
                    form.addRow(lab, w)
                    w.setToolTip(p.help)
                    continue
            else:
                e = QDoubleSpinBox()
                e.setRange(max(p.minimum, -1e12), min(p.maximum, 1e12))
                e.setDecimals(4)
                e.setValue(float(v))
            e.setToolTip(p.help)
            self.editors[p.name] = e
            lab = p.title + (f" [{p.unit}]" if p.unit else "")
            form.addRow(lab, e)

    def _browse(self, ed: QLineEdit):
        f, _ = QFileDialog.getOpenFileName(self, "Choose file", ed.text())
        if f:
            ed.setText(f)

    def values(self) -> Dict[str, Any]:
        out = {}
        for p in self.params:
            e = self.editors[p.name]
            if p.kind == "bool":
                out[p.name] = e.isChecked()
            elif p.kind == "int":
                out[p.name] = e.value()
            elif p.kind == "choice" or p.kind.startswith("ref:"):
                out[p.name] = e.currentText()
            elif p.kind in ("str", "file"):
                out[p.name] = e.text()
            else:
                out[p.name] = e.value()
        return out


class CheckList(QListWidget):
    """List of checkable strings that remembers check order."""

    def __init__(self, items: List[str], checked: List[str], parent=None):
        super().__init__(parent)
        self._order = [c for c in checked if c in items]
        for it in items:
            li = QListWidgetItem(it)
            li.setFlags(li.flags() | Qt.ItemIsUserCheckable)
            li.setCheckState(Qt.Checked if it in checked else Qt.Unchecked)
            self.addItem(li)
        self.itemChanged.connect(self._changed)

    def _changed(self, item):
        t = item.text()
        if item.checkState() == Qt.Checked and t not in self._order:
            self._order.append(t)
        elif item.checkState() != Qt.Checked and t in self._order:
            self._order.remove(t)

    def checked(self) -> List[str]:
        return list(self._order)

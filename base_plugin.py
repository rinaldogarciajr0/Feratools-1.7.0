from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction


class FeraPluginBase:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.icon_path = ""
        self.action_name = ""
        self.action_tooltip = ""

    def initGui(self):
        self.action = QAction(QIcon(self.icon_path), self.action_name, self.iface.mainWindow())
        if self.action_tooltip:
            self.action.setToolTip(self.action_tooltip)
        self.action.triggered.connect(self.run)
        return self.action

    def unload(self):
        if self.action:
            self.action = None

    def run(self):
        raise NotImplementedError("Subclasses must implement run()")

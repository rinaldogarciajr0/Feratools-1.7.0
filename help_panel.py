from qgis.PyQt.QtWidgets import QTextBrowser


def create_help_panel(html):
    panel = QTextBrowser()
    panel.setOpenExternalLinks(False)
    panel.setMinimumWidth(260)
    panel.setHtml(html)
    return panel

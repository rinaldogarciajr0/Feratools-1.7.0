import os
import re
import shutil
import tempfile
import unicodedata
from urllib.parse import unquote, urljoin, urlparse
from urllib.request import Request, urlopen

from qgis.PyQt.QtCore import QSettings
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (
    QAction,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)
from qgis.core import Qgis, QgsFeature, QgsProject, QgsVectorLayer, QgsWkbTypes

from .exportar_dialog import ExportarDialog
from .help_panel import create_help_panel


PLUGIN_MENU = "&FeraTools"
SETTINGS_KEY = "feratools/fbds"
ALLOWED_URL_HOSTS = {"geo.fbds.org.br"}
SOURCE_FBDS = "FBDS"
DATA_TYPES = [
    ("Hidrografia", "HIDROGRAFIA", "Hidrografia"),
    ("Nascentes", "NASCENTES", "Nascentes"),
]
FBDS_PATTERNS = {
    "HIDROGRAFIA": ["RIOS_SIMPLES", "RIOS_DUPLOS"],
    "NASCENTES": ["NASCENTES"],
}
UF_LIST = [
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG",
    "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
]
URL_TIMEOUT = 120


class FbdsDownloaderPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.toolbar_action = None
        self.menu_action = None
        self.context_action = None
        self.settings = QSettings()
        self.icon_path = os.path.join(os.path.dirname(__file__), "icon_export.svg")

    def initGui(self):
        self.toolbar_action = QAction(
            QIcon(self.icon_path),
            "Baixar hidrografia",
            self.iface.mainWindow(),
        )
        self.toolbar_action.setToolTip("Baixar hidrografia da FBDS")
        self.toolbar_action.triggered.connect(self.run)
        self.iface.addToolBarIcon(self.toolbar_action)

        self.menu_action = QAction(QIcon(self.icon_path), "Baixar hidrografia", self.iface.mainWindow())
        self.menu_action.triggered.connect(self.run)
        self.iface.addPluginToMenu(PLUGIN_MENU, self.menu_action)

        self.context_action = QAction(QIcon(self.icon_path), "Baixar hidrografia", self.iface.mainWindow())
        self.context_action.triggered.connect(self.run)
        self.iface.addCustomActionForLayerType(
            self.context_action,
            "FeraTools",
            Qgis.LayerType.Vector,
            True,
        )

    def unload(self):
        if self.toolbar_action:
            self.iface.removeToolBarIcon(self.toolbar_action)
            self.toolbar_action = None

        if self.menu_action:
            self.iface.removePluginMenu(PLUGIN_MENU, self.menu_action)
            self.menu_action = None

        if self.context_action:
            try:
                self.iface.removeCustomActionForLayerType(self.context_action)
            except Exception:
                pass
            self.context_action = None

    def run(self):
        dialog = FbdsDownloaderDialog(self.settings, self.iface, self.iface.mainWindow())
        dialog.exec_()


class FbdsDownloaderDialog(QDialog):
    def __init__(self, settings, iface, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.iface = iface
        self.setWindowTitle("Baixar hidrografia")
        self.setMinimumWidth(900)

        main_layout = QHBoxLayout(self)
        controls = QWidget()
        layout = QVBoxLayout(controls)
        form = QFormLayout()

        self.data_type_combo = QComboBox()
        for label, data_key, folder_name in DATA_TYPES:
            self.data_type_combo.addItem(label, {"data_key": data_key, "folder_name": folder_name})
        form.addRow("Dado", self.data_type_combo)

        self.uf_combo = QComboBox()
        self.uf_combo.addItems(UF_LIST)
        saved_uf = str(self.settings.value(f"{SETTINGS_KEY}/uf", "MG")).upper()
        if saved_uf in UF_LIST:
            self.uf_combo.setCurrentText(saved_uf)
        self.uf_combo.currentTextChanged.connect(self._uf_changed)
        form.addRow("UF", self.uf_combo)

        self.source_label = QLabel(SOURCE_FBDS)
        form.addRow("Fonte", self.source_label)

        self.municipios_edit = QPlainTextEdit()
        self.municipios_edit.setPlaceholderText("Exemplo: Mendes, Vassouras")
        self.municipios_edit.setFixedHeight(110)
        form.addRow("Municípios selecionados", self.municipios_edit)

        layout.addLayout(form)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        layout.addWidget(self.progress)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Baixar")
        buttons.accepted.connect(self._download)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        main_layout.addWidget(controls, 3)
        main_layout.addWidget(self._create_help_panel(), 2)

    def _create_help_panel(self):
        return create_help_panel(
            """
            <h2>Baixar Hidrografia</h2>
            <p>
            Baixa dados de hidrografia ou nascentes da FBDS para os munic&iacute;pios informados.
            </p>
            <p>
            Informe a UF e liste um ou mais munic&iacute;pios. Os nomes podem ser separados por v&iacute;rgula,
            ponto e v&iacute;rgula ou quebra de linha.
            </p>
            <ul>
              <li><b>Dado</b> define se ser&atilde;o buscados rios ou nascentes.</li>
              <li><b>UF</b> deve ter duas letras.</li>
              <li>Ao final, as camadas baixadas podem ser adicionadas temporariamente ou enviadas para exporta&ccedil;&atilde;o.</li>
              <li>Os arquivos s&atilde;o obtidos apenas da fonte FBDS permitida pela ferramenta.</li>
            </ul>
            """
        )

    def _uf_changed(self, uf):
        self.municipios_edit.clear()

    def _download(self):
        uf = self.uf_combo.currentText().strip().upper()
        municipios = self._parse_municipios(self.municipios_edit.toPlainText())
        sources = self._selected_sources()

        if not uf or len(uf) != 2:
            QMessageBox.warning(self, "FeraTools", "Informe a UF com 2 letras.")
            return

        if SOURCE_FBDS in sources and not municipios:
            QMessageBox.warning(self, "FeraTools", "Informe ao menos um município.")
            return

        if not sources:
            QMessageBox.warning(self, "FeraTools", "Selecione ao menos uma fonte.")
            return

        data = self.data_type_combo.currentData()
        label = self.data_type_combo.currentText()
        base_folder = tempfile.mkdtemp(prefix=f"feratools_hidro_{data['folder_name']}_")
        os.makedirs(base_folder, exist_ok=True)

        self.settings.setValue(f"{SETTINGS_KEY}/uf", uf)
        self.progress.setValue(0)
        total_steps = self._total_steps(sources, municipios)

        results = []
        step_index = 0
        if SOURCE_FBDS in sources:
            for municipio in municipios:
                self.status_label.setText(f"Baixando {municipio} ({SOURCE_FBDS})...")
                QApplication.processEvents()
                result = self._download_fbds_municipio(
                    uf,
                    municipio,
                    data["data_key"],
                    base_folder,
                    step_index,
                    total_steps,
                )
                result["fonte"] = SOURCE_FBDS
                results.append(result)
                step_index += 1

        downloaded_paths = []
        for item in results:
            downloaded_paths.extend(item["paths"])

        layer_name = f"{label} ({sources[0]})" if len(sources) == 1 else label
        action_text, added_layers = self._handle_downloaded_layers(downloaded_paths, layer_name)
        try:
            shutil.rmtree(base_folder)
        except Exception:
            pass

        lines = [
            f"{item['fonte']} - {item['municipio']}: {item['status']} | arquivos: {item['baixados']} | erros: {item['erros']}"
            for item in results
        ]

        message_parts = [
            "Processo finalizado.",
            f"Fonte: {', '.join(sources)}",
            f"Tipo: {label}",
            f"UF: {uf}",
            f"Itens processados: {len(results)}",
            "",
            "\n".join(lines),
            "",
            action_text,
        ]
        message = "\n".join(message_parts)
        self.status_label.setText("Processo finalizado.")
        QMessageBox.information(self, "FeraTools", message)

    def _selected_sources(self):
        return [SOURCE_FBDS]

    def _total_steps(self, sources, municipios):
        total = 0
        if SOURCE_FBDS in sources:
            total += len(municipios)
        return max(total, 1)

    def _download_fbds_municipio(self, uf, municipio_digitado, data_key, base_folder, municipio_index, total_municipios):
        municipio = self._normalize_municipio(municipio_digitado)
        url_base = f"https://geo.fbds.org.br/{uf}/{municipio}/HIDROGRAFIA/"
        output_folder = os.path.join(base_folder, municipio)
        os.makedirs(output_folder, exist_ok=True)
        self._set_progress(municipio_index, total_municipios, 5)

        try:
            self.status_label.setText(f"Acessando FBDS: {municipio_digitado}...")
            QApplication.processEvents()
            content = self._read_url(url_base, URL_TIMEOUT).decode("utf-8", errors="ignore")
        except Exception:
            self._set_progress(municipio_index, total_municipios, 100)
            return self._result(municipio_digitado, municipio, "Erro ao acessar", 0, 1, 0, output_folder, url_base)

        self._set_progress(municipio_index, total_municipios, 20)
        patterns = FBDS_PATTERNS[data_key]
        links = []
        for pattern in patterns:
            links.extend(re.findall(r'href="([^"]*' + re.escape(pattern) + r'[^"]*)"', content))
        links = sorted(set(links))
        if not links:
            self._set_progress(municipio_index, total_municipios, 100)
            return self._result(municipio_digitado, municipio, "Nenhum arquivo encontrado", 0, 0, 0, output_folder, url_base)

        downloaded = 0
        errors = 0
        downloaded_paths = []
        for link in links:
            try:
                file_url = urljoin(url_base, link)
                file_name = unquote(os.path.basename(urlparse(file_url).path))
                output_path = os.path.join(output_folder, file_name)
                self.status_label.setText(f"Baixando {file_name}...")
                QApplication.processEvents()
                with open(output_path, "wb") as output_file:
                    output_file.write(self._read_url(file_url, URL_TIMEOUT))
                downloaded += 1
                downloaded_paths.append(output_path)
            except Exception:
                errors += 1
            file_step = 20 + int((downloaded + errors) / len(links) * 60)
            self._set_progress(municipio_index, total_municipios, file_step)

        self.status_label.setText(f"Preparando camadas de {municipio_digitado}...")
        QApplication.processEvents()
        self._set_progress(municipio_index, total_municipios, 100)
        status = "Concluído" if errors == 0 else "Parcial"
        return self._result(
            municipio_digitado,
            municipio,
            status,
            downloaded,
            errors,
            0,
            output_folder,
            url_base,
            self._shapefile_paths(downloaded_paths, patterns),
        )

    def _shapefile_paths(self, paths, patterns):
        shapefiles = []
        for path in sorted(paths):
            file_name = os.path.basename(path)
            if file_name.lower().endswith(".shp") and any(pattern in file_name.upper() for pattern in patterns):
                shapefiles.append(path)
        return shapefiles

    def _add_downloaded_layers(self, paths):
        layers = self._temporary_layers_from_paths(paths)
        for layer in layers:
            QgsProject.instance().addMapLayer(layer)
        return layers

    def _set_progress(self, municipio_index, total_municipios, local_percent):
        if total_municipios <= 0:
            self.progress.setValue(0)
            return
        value = int(((municipio_index + (local_percent / 100.0)) / total_municipios) * 100)
        self.progress.setValue(max(0, min(100, value)))
        QApplication.processEvents()

    def _handle_downloaded_layers(self, paths, layer_name):
        if not paths:
            return "Nenhuma camada foi encontrada para adicionar ou exportar.", 0

        layers = self._temporary_layers_from_paths(paths, layer_name)
        if not layers:
            return "Nenhuma camada válida foi criada.", 0

        answer = QMessageBox.question(
            self,
            "Exportar",
            "Deseja exportar as camadas baixadas pelo FeraTools?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if answer != QMessageBox.Yes:
            for layer in layers:
                QgsProject.instance().addMapLayer(layer)
            return f"Camadas temporárias adicionadas ao QGIS: {len(layers)}", len(layers)

        exported = 0
        for layer in layers:
            dialog = ExportarDialog(layer, self)
            if dialog.exec_() == dialog.Accepted:
                exported += 1
        return f"Camadas enviadas para exportação: {exported}", exported

    def _temporary_layers_from_paths(self, paths, layer_name=""):
        layers = []
        for path in sorted(paths):
            if path.startswith("memory:"):
                memory_layer = self._prepared_memory_layers.get(path)
            else:
                source = QgsVectorLayer(path, os.path.splitext(os.path.basename(path))[0], "ogr")
                if not source.isValid():
                    continue
                memory_layer = self._copy_to_memory_layer(source)
            if memory_layer and memory_layer.isValid():
                layers.append(memory_layer)
        if len(layers) <= 1:
            if layers and layer_name:
                layers[0].setName(layer_name)
            return layers

        merged_layer = self._merge_layers(layers, layer_name)
        return [merged_layer] if merged_layer else layers

    def _merge_layers(self, layers, layer_name):
        valid_layers = [layer for layer in layers if layer and layer.isValid()]
        if not valid_layers:
            return None

        geometry_types = {QgsWkbTypes.displayString(layer.wkbType()) for layer in valid_layers}
        geometry_name = geometry_types.pop() if len(geometry_types) == 1 else "GeometryCollection"
        crs = valid_layers[0].crs().authid()
        uri = geometry_name
        if crs:
            uri += f"?crs={crs}"

        memory_layer = QgsVectorLayer(uri, layer_name or valid_layers[0].name(), "memory")
        if not memory_layer.isValid():
            return None

        fields = valid_layers[0].fields()
        provider = memory_layer.dataProvider()
        provider.addAttributes(fields)
        memory_layer.updateFields()

        merged_features = []
        for source in valid_layers:
            for source_feature in source.getFeatures():
                feature = QgsFeature(memory_layer.fields())
                feature.setGeometry(source_feature.geometry())
                attributes = []
                for field in memory_layer.fields():
                    source_index = source.fields().indexFromName(field.name())
                    attributes.append(source_feature[source_index] if source_index >= 0 else None)
                feature.setAttributes(attributes)
                merged_features.append(feature)

        if merged_features:
            provider.addFeatures(merged_features)
        memory_layer.updateExtents()
        if merged_features and memory_layer.featureCount() == 0:
            return None
        return memory_layer

    @property
    def _prepared_memory_layers(self):
        if not hasattr(self, "_prepared_layers"):
            self._prepared_layers = {}
        return self._prepared_layers

    def _register_prepared_layer(self, layer):
        key = f"memory:{id(layer)}"
        self._prepared_memory_layers[key] = layer
        return key

    def _copy_to_memory_layer(self, source):
        geometry_name = QgsWkbTypes.displayString(source.wkbType())
        crs = source.crs().authid()
        uri = geometry_name
        if crs:
            uri += f"?crs={crs}"

        memory_layer = QgsVectorLayer(uri, source.name(), "memory")
        if not memory_layer.isValid():
            return None

        provider = memory_layer.dataProvider()
        provider.addAttributes(source.fields())
        memory_layer.updateFields()

        features = []
        for source_feature in source.getFeatures():
            feature = QgsFeature(memory_layer.fields())
            feature.setGeometry(source_feature.geometry())
            feature.setAttributes(source_feature.attributes())
            features.append(feature)

        if features:
            provider.addFeatures(features)
        memory_layer.updateExtents()
        return memory_layer

    def _read_url(self, url, timeout):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_URL_HOSTS:
            raise Exception("URL não permitida.")

        request = Request(
            url,
            headers={
                "User-Agent": "FeraTools QGIS",
                "Accept": "*/*",
            },
        )
        with urlopen(request, timeout=timeout) as response:  # nosec B310 - URL scheme and host are allowlisted above.
            return response.read()

    def _normalize_search_text(self, text):
        normalized = unicodedata.normalize("NFKD", str(text))
        normalized = "".join(char for char in normalized if not unicodedata.combining(char))
        return re.sub(r"[^a-z0-9]+", "", normalized.lower())

    def _parse_municipios(self, text):
        values = [item.strip() for item in re.split(r"[,;|\r\n]+", text) if item.strip()]
        unique = []
        seen = set()
        for value in values:
            key = value.upper()
            if key in seen:
                continue
            seen.add(key)
            unique.append(value)
        return unique

    def _normalize_municipio(self, municipio):
        text = unicodedata.normalize("NFKD", municipio)
        text = "".join(char for char in text if not unicodedata.combining(char))
        text = text.strip().upper()
        text = re.sub(r"[^A-Z0-9]+", "_", text)
        return text.strip("_")

    def _result(self, municipio, normalized, status, downloaded, errors, layers_added=0, folder="", url="", paths=None):
        return {
            "municipio": municipio,
            "municipio_normalizado": normalized,
            "status": status,
            "baixados": downloaded,
            "erros": errors,
            "camadas": layers_added,
            "paths": paths or [],
            "pasta": folder,
            "url": url,
        }

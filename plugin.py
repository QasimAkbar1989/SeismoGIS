"""QGIS UI and project integration."""
from datetime import datetime, timedelta
from pathlib import Path
from configparser import ConfigParser
from html import escape
import json
import os

from qgis.PyQt.QtCore import Qt, QDate, pyqtSignal
from qgis.PyQt.QtGui import QIcon, QColor
from qgis.PyQt.QtSvg import QSvgWidget
from qgis.PyQt.QtWidgets import (QAction,QDialog,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,QPushButton,
    QComboBox,QCheckBox,QListWidget,QListWidgetItem,QDateEdit,QDoubleSpinBox,QSpinBox,QLineEdit,
    QFileDialog,QMessageBox,QTabWidget,QWidget,QProgressBar,QPlainTextEdit,QScrollArea,QSizePolicy,QTextBrowser)
from qgis.core import (QgsApplication,QgsProject,QgsTask,QgsVectorLayer,QgsRasterLayer,QgsGeometry,
    QgsCoordinateReferenceSystem,QgsCoordinateTransform,QgsMapLayerProxyModel,QgsMarkerSymbol,
    QgsGraduatedSymbolRenderer,QgsRendererRange,QgsRuleBasedRenderer,QgsColorRampShader,QgsRasterShader,
    QgsSingleBandPseudoColorRenderer,QgsWkbTypes)
from qgis.gui import QgsMapLayerComboBox

from . import core

def search_bounds(geometry):
    """WGS84 bounds in the same west, south, east, north order as the APIs."""
    box=geometry.boundingBox()
    return [max(-180,box.xMinimum()),max(-90,box.yMinimum()),
            min(180,box.xMaximum()),min(90,box.yMaximum())]

def buffer_search_area(original, distance_km, project):
    """Approximate local/regional metric buffer via a centred AEQD projection."""
    if distance_km==0:
        return QgsGeometry(original)
    box=original.boundingBox()
    if box.width()>30 or box.height()>30:
        raise ValueError("A metric buffer is intended for local or regional areas (up to 30°). Choose a larger exact area instead.")
    center=box.center()
    wgs=QgsCoordinateReferenceSystem("EPSG:4326")
    local=QgsCoordinateReferenceSystem.fromProj(
        f"+proj=aeqd +lat_0={center.y():.10f} +lon_0={center.x():.10f} +datum=WGS84 +units=m +no_defs")
    if not local.isValid():
        raise ValueError("Could not construct a local metric CRS for the buffer")
    # Densify long geographic edges before projection; approximate curved
    # boundaries with 32 segments per quadrant in projected metres.
    geometry=original.densifyByDistance(0.1)
    geometry.transform(QgsCoordinateTransform(wgs,local,project))
    geometry=geometry.buffer(distance_km*1000,32)
    if geometry.isEmpty():
        raise ValueError("Could not buffer the selected search area")
    geometry=geometry.densifyByDistance(5000)
    geometry.transform(QgsCoordinateTransform(local,wgs,project))
    box=geometry.boundingBox()
    if (geometry.isEmpty() or not geometry.isGeosValid() or not box.isFinite() or
        box.xMinimum() < -180 or box.xMaximum()>180 or
        box.yMinimum() < -90 or box.yMaximum()>90 or box.width()>180):
        raise ValueError("Buffered area crosses the antimeridian or is invalid. Reduce the buffer or split the area.")
    return geometry

def configure_search_area(cfg, original, distance_km, project):
    geometry=buffer_search_area(original,distance_km,project)
    cfg.update(original_aoi_wkt=original.asWkt(),original_bounds=search_bounds(original),
               search_buffer_km=distance_km,aoi_wkt=geometry.asWkt(),bounds=search_bounds(geometry))
    return cfg

def create_about_tab(parent):
    """Use the same approved plain-text description as QGIS Plugin Manager."""
    folder=Path(__file__).parent
    parser=ConfigParser(interpolation=None)
    parser.read(str(folder/"metadata.txt"),encoding="utf-8")
    about=parser["general"]["about"].splitlines()
    bullet_lines=[line.strip()[1:].strip() for line in about if line.strip().startswith("•")]
    feature_html="".join("<li>"+escape(line)+"</li>" for line in bullet_lines)
    description=QTextBrowser()
    description.setObjectName("SeismoGISDescription")
    description.setFrameShape(QTextBrowser.NoFrame)
    description.setMinimumWidth(225)
    description.setHtml("<h3 style='margin-top:0'>About SeismoGIS V1</h3>"
                        "<p>"+escape(about[0])+"</p><h4>Key features</h4>"
                        "<ul style='margin-left:0; padding-left:16px'>"+feature_html+"</ul>")
    # Both panes scroll independently at small dialog sizes; this prevents
    # wrapped text or the lower workflow nodes from being silently clipped.
    diagram=QSvgWidget(str(folder/"workflow.svg"))
    diagram.setObjectName("SeismoGISWorkflow")
    if hasattr(diagram.renderer(),"setAspectRatioMode"):
        diagram.renderer().setAspectRatioMode(Qt.KeepAspectRatio)
    diagram.setMinimumSize(345,485)
    diagram.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
    chart_scroll=QScrollArea()
    chart_scroll.setObjectName("SeismoGISWorkflowScroll")
    chart_scroll.setWidgetResizable(True)
    chart_scroll.setFrameShape(QScrollArea.NoFrame)
    chart_scroll.setMinimumWidth(365)
    chart_scroll.setWidget(diagram)
    content=QWidget(parent)
    layout=QHBoxLayout(content)
    layout.setContentsMargins(8,8,8,8)
    layout.setSpacing(12)
    layout.addWidget(description,4)
    layout.addWidget(chart_scroll,5)
    return content

class SeismoGIS:
    def __init__(self,iface):
        self.iface=iface
        self.dialog=None
        self.action=None
    def initGui(self):
        self.action=QAction(QIcon(str(Path(__file__).with_name("icon.svg"))),"SeismoGIS V1",self.iface.mainWindow())
        self.action.triggered.connect(self.open)
        self.iface.addPluginToMenu("&SeismoGIS",self.action); self.iface.addToolBarIcon(self.action)
    def unload(self):
        if self.dialog and self.dialog.task: self.dialog.task.cancel()
        if self.dialog: self.dialog.close()
        if self.action: self.iface.removePluginMenu("&SeismoGIS",self.action); self.iface.removeToolBarIcon(self.action)
    def open(self):
        if self.dialog is None: self.dialog=QuakeDialog(self.iface)
        self.dialog.show(); self.dialog.raise_(); self.dialog.activateWindow()

class QuakeDialog(QDialog):
    status_message=pyqtSignal(str)

    def __init__(self,iface):
        super().__init__(iface.mainWindow())
        self.iface=iface; self.task=None; self.providers=[]
        self.setWindowTitle("SeismoGIS V1 — Earthquake & site data")
        self.setMinimumSize(720,650)
        main=QVBoxLayout(self)
        heading=QLabel("SeismoGIS V1")
        heading.setStyleSheet("font-size: 23px; font-weight: 700; color: #287c83;")
        main.addWidget(heading); main.addWidget(QLabel("Earthquake catalogues and strong motion | Dr. Eng. Ahmad Qasim Akbar"))
        tabs=QTabWidget(); main.addWidget(tabs)
        query=QWidget(); q=QFormLayout(query)
        query_scroll=QScrollArea();query_scroll.setWidgetResizable(True)
        query_scroll.setFrameShape(QScrollArea.NoFrame);query_scroll.setWidget(query)
        tabs.addTab(query_scroll,"Search area && filters")
        self.area=QComboBox()
        self.area.addItems(["Current map extent","Polygon layer (all features)","Polygon layer (selected features)","Worldwide"])
        self.poly=QgsMapLayerComboBox(); self.poly.setFilters(QgsMapLayerProxyModel.PolygonLayer)
        self.area.currentIndexChanged.connect(lambda i:self.poly.setEnabled(i in (1,2))); self.poly.setEnabled(False)
        q.addRow("Area of interest",self.area); q.addRow("Project polygon",self.poly)
        self.buffer_km=self.spin(0,500,0,1)
        self.buffer_km.setSuffix(" km")
        self.buffer_km.setToolTip("0 km searches the exact study area. A positive value also searches the surrounding region.")
        self.area.currentIndexChanged.connect(lambda i:self.buffer_km.setEnabled(i!=3))
        q.addRow("Search buffer",self.buffer_km)
        self.start=QDateEdit(QDate.currentDate().addYears(-1)); self.end=QDateEdit(QDate.currentDate())
        for edit in (self.start,self.end): edit.setCalendarPopup(True); edit.setDisplayFormat("yyyy-MM-dd")
        q.addRow("Start date (UTC)",self.start); q.addRow("End date (inclusive UTC)",self.end)
        self.minmag=self.spin(-3,12,3,1); self.maxmag=self.spin(-3,12,10,1)
        q.addRow("Minimum magnitude",self.minmag); q.addRow("Maximum magnitude",self.maxmag)
        self.zoom_results=QCheckBox("Zoom to retrieved earthquake points")
        self.zoom_results.setChecked(True)
        q.addRow(self.zoom_results)
        info=QLabel("0 km searches the exact area. Set a buffer (e.g. 50 km) to include nearby earthquakes. Results are clipped to the actual search area."); info.setWordWrap(True); q.addRow(info)
        catalog=QWidget(); cl=QVBoxLayout(catalog); tabs.addTab(catalog,"Catalogues")
        self.list=QListWidget(); cl.addWidget(self.list)
        for p in core.PROVIDERS:self.add_provider(p,checked=p[0] in ("USGS / NEIC","ISC","EMSC","GFZ GEOFON"))
        row=QHBoxLayout(); cl.addLayout(row)
        for name,fn in [("Select all",lambda:self.set_all(True)),("Clear all",lambda:self.set_all(False)),("Discover FDSN providers",self.discover)]:
            b=QPushButton(name); b.clicked.connect(fn); row.addWidget(b)
        custom=QHBoxLayout(); self.custom_name=QLineEdit(); self.custom_name.setPlaceholderText("Organization")
        self.custom_url=QLineEdit(); self.custom_url.setPlaceholderText("FDSN event query URL")
        custom.addWidget(self.custom_name); custom.addWidget(self.custom_url); b=QPushButton("Add");b.clicked.connect(self.add_custom);custom.addWidget(b);cl.addLayout(custom)
        cl.addStretch(1)
        motion=QWidget(); m=QFormLayout(motion)
        motion_scroll=QScrollArea();motion_scroll.setWidgetResizable(True)
        motion_scroll.setFrameShape(QScrollArea.NoFrame);motion_scroll.setWidget(motion)
        tabs.addTab(motion_scroll,"Ground motion")
        self.esm=QCheckBox("INGV / ORFEUS ESM station records");self.esm.setChecked(False);m.addRow(self.esm)
        self.shake=QCheckBox("USGS ShakeMap grids, uncertainties and station records");self.shake.setChecked(False);m.addRow(self.shake)
        self.shake_max=QSpinBox();self.shake_max.setRange(1,500);self.shake_max.setValue(5);m.addRow("Maximum ShakeMap events (largest first)",self.shake_max)
        self.keep_raw=QCheckBox("Keep original ShakeMap XML and station JSON (unmodified)");self.keep_raw.setChecked(True);m.addRow(self.keep_raw)
        explain=QLabel("For faster earthquake catalogue retrieval, these downloads are off by default. Enable them if you need station records, PGV, MMI, spectral acceleration or uncertainty grids. Original provider files, if retained, are unmodified.");explain.setWordWrap(True);m.addRow(explain)
        tabs.addTab(create_about_tab(tabs),"About && Workflow")
        self.output=QLineEdit(str(Path.home()/"SeismoGIS_results"));b=QPushButton("Browse…");b.clicked.connect(self.browse_output)
        outrow=QHBoxLayout();outrow.addWidget(QLabel("Output folder"));outrow.addWidget(self.output);outrow.addWidget(b);main.addLayout(outrow)
        self.log=QPlainTextEdit(); self.log.setReadOnly(True);self.log.setMaximumHeight(125); self.log.setPlaceholderText("Provider and product status appears here.");main.addWidget(self.log)
        self.status_message.connect(self.log.appendPlainText,Qt.QueuedConnection)
        self.progress=QProgressBar();main.addWidget(self.progress)
        controls=QHBoxLayout(); main.addLayout(controls)
        self.download=QPushButton("Retrieve && add to QGIS");self.download.setStyleSheet("QPushButton { background:#287c83;color:white;padding:8px;font-weight:bold;border-radius:4px; }");self.download.clicked.connect(self.begin);controls.addWidget(self.download)
        self.cancel=QPushButton("Cancel task");self.cancel.setEnabled(False);self.cancel.clicked.connect(self.stop);controls.addWidget(self.cancel)
        b=QPushButton("Close");b.clicked.connect(self.close);controls.addWidget(b)
    def spin(self,lo,hi,val,dec):
        s=QDoubleSpinBox();s.setDecimals(dec);s.setRange(lo,hi);s.setValue(val);return s
    def add_provider(self,p,checked=False):
        if p[1] in [x[1] for x in self.providers]: return
        i=QListWidgetItem(p[0]);i.setToolTip(p[1]+"\n"+p[2]);i.setFlags(i.flags()|Qt.ItemIsUserCheckable)
        i.setCheckState(Qt.Checked if checked else Qt.Unchecked); self.providers.append(p);self.list.addItem(i)
    def set_all(self,enabled):
        for i in range(self.list.count()): self.list.item(i).setCheckState(Qt.Checked if enabled else Qt.Unchecked)
    def add_custom(self):
        name=self.custom_name.text().strip();url=self.custom_url.text().strip().rstrip("/")
        from urllib.parse import urlparse
        if not name or urlparse(url).scheme not in ("https","http") or not urlparse(url).netloc:
            QMessageBox.warning(self,"Invalid service","Enter the organization and an HTTP(S) FDSN event endpoint.");return
        if not url.endswith("/query"):url+="/query"
        self.add_provider((name,url,name,"text"),True)
    def browse_output(self):
        path=QFileDialog.getExistingDirectory(self,"Output folder",self.output.text())
        if path:self.output.setText(path)
    def set_busy(self,task):
        self.task=task;self.download.setEnabled(task is None);self.cancel.setEnabled(task is not None)
    def stop(self):
        if self.task:self.task.cancel();self.log.appendPlainText("Cancellation requested. Waiting for current request to end…")
    def discover(self):
        if self.task:return
        self.log.setPlainText("Discovering registered FDSN event services…")
        def work(task):return core.discover(task.isCanceled)
        def done(err,result=None):
            self.set_busy(None)
            if err:self.log.appendPlainText(str(err));return
            for p in result or []:self.add_provider(p)
            self.log.appendPlainText(f"Discovered {len(result or [])} additional services. Select the catalogues you need.")
        task=QgsTask.fromFunction("SeismoGIS: discover FDSN services",work,on_finished=done);self.set_busy(task);QgsApplication.taskManager().addTask(task)
    def aoi(self):
        mode=self.area.currentIndex();project=QgsProject.instance();crs=QgsCoordinateReferenceSystem("EPSG:4326")
        if mode==3:
            return QgsGeometry.fromWkt("POLYGON((-180 -90,180 -90,180 90,-180 90,-180 -90))")
        if mode==0:
            canvas=self.iface.mapCanvas()
            geom=QgsGeometry.fromRect(canvas.extent())
            # Densify extent edges before transformation in non-geographic projections.
            geom=geom.densifyByCount(30)
            source=canvas.mapSettings().destinationCrs()
        else:
            layer=self.poly.currentLayer()
            if layer is None:raise ValueError("Select a polygon layer")
            features=layer.selectedFeatures() if mode==2 else layer.getFeatures()
            parts=[f.geometry().makeValid() for f in features if f.hasGeometry() and not f.geometry().isEmpty()]
            if not parts:raise ValueError("No polygon features available")
            geom=QgsGeometry.unaryUnion(parts);source=layer.crs()
        if not source.isValid():raise ValueError("AOI has no valid coordinate reference system")
        if source!=crs:geom.transform(QgsCoordinateTransform(source,crs,project))
        if geom.isEmpty() or not geom.isGeosValid() or geom.type()!=QgsWkbTypes.PolygonGeometry:raise ValueError("AOI must be a non-empty valid polygon")
        box=geom.boundingBox()
        if box.xMinimum() < -180.00001 or box.xMaximum()>180.00001 or box.yMinimum() < -90.00001 or box.yMaximum()>90.00001 or box.width()>180:
            raise ValueError("AOI crosses the antimeridian, exceeds valid WGS 84 bounds, or spans >180°. Split it or use Worldwide.")
        return geom
    def begin(self):
        if self.task:return
        try:
            geom=self.aoi()
            distance_km=0. if self.area.currentIndex()==3 else self.buffer_km.value()
            start=datetime.combine(self.start.date().toPyDate(),datetime.min.time())
            end=datetime.combine(self.end.date().toPyDate()+timedelta(days=1),datetime.min.time())-timedelta(milliseconds=1)
            if end<=start:raise ValueError("End date must be on or after start date")
            if self.minmag.value()>self.maxmag.value():raise ValueError("Minimum magnitude exceeds maximum magnitude")
            providers=[p for i,p in enumerate(self.providers) if self.list.item(i).checkState()==Qt.Checked]
            if not providers and not (self.esm.isChecked() or self.shake.isChecked()):raise ValueError("Select at least one source or product")
            if not self.output.text().strip():raise ValueError("Choose an output folder")
            parent=Path(self.output.text()).expanduser();parent.mkdir(parents=True,exist_ok=True)
            out=parent/("SeismoGIS_"+datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
            cfg=dict(area_mode=self.area.currentText(),providers=providers,start=start,end=end,minmag=self.minmag.value(),maxmag=self.maxmag.value(),
                     zoom_results=self.zoom_results.isChecked(),
                     esm=self.esm.isChecked(),shake=self.shake.isChecked(),shake_max=self.shake_max.value(),
                     keep_raw=self.keep_raw.isChecked(),outdir=str(out))
            configure_search_area(cfg,geom,distance_km,QgsProject.instance())
        except Exception as e:
            QMessageBox.warning(self,"Check settings",str(e));return
        self.start_retrieval(cfg)

    def start_retrieval(self,cfg):
        self.log.setPlainText("Retrieving data. Provider requests run in the background. Output: "+cfg["outdir"])
        w,s,e,n=cfg["bounds"]
        self.log.appendPlainText(f"Search buffer: {cfg['search_buffer_km']:g} km | WGS84 extent: W {w:.5f}, S {s:.5f}, E {e:.5f}, N {n:.5f}")
        self.log.appendPlainText(f"Period UTC: {cfg['start']:%Y-%m-%d} to {cfg['end']:%Y-%m-%d} | Magnitude {cfg['minmag']:g}–{cfg['maxmag']:g}")
        self.progress.setValue(0)
        def work(task):return core.run(cfg,task.isCanceled,task.setProgress,self.status_message.emit)
        def done(err,result=None):
            self.set_busy(None)
            if err or not result:self.log.appendPlainText("Task stopped: "+str(err));return
            self.finish(result,zoom_results=cfg["zoom_results"])
            self.offer_nearby_search(cfg,result)
        task=QgsTask.fromFunction("SeismoGIS: retrieve seismic data",work,on_finished=done)
        task.progressChanged.connect(lambda p:self.progress.setValue(int(p)));self.set_busy(task);QgsApplication.taskManager().addTask(task)
    def offer_nearby_search(self,cfg,result):
        # Never widen a scientific search without explicit consent. Retry uses
        # the captured original geometry and identical date/magnitude settings.
        if (result["counts"].get("earthquakes_original",0) or not cfg["providers"] or
            cfg["search_buffer_km"]!=0 or cfg["area_mode"]=="Worldwide"):
            return
        names={p[0] for p in cfg["providers"]}
        successful={r["source"] for r in result["logs"] if r["status"]=="success"}
        if not names.issubset(successful):
            self.log.appendPlainText("Some catalogues failed; inspect their errors before expanding the search.")
            return
        original=QgsGeometry.fromWkt(cfg["original_aoi_wkt"])
        box=original.boundingBox()
        if box.width()>30 or box.height()>30:
            return
        choice=QMessageBox.question(self,"No earthquakes in selected area",
            "The selected catalogues returned no earthquake points inside the search area. "
            "Would you like to retry with a 50 km buffer, using the same dates, magnitudes and sources?",
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)
        if choice!=QMessageBox.Yes:
            return
        try:
            retry=dict(cfg)
            configure_search_area(retry,original,50.,QgsProject.instance())
            retry["outdir"]=str(Path(cfg["outdir"]).parent/("SeismoGIS_"+datetime.now().strftime("%Y%m%d_%H%M%S_%f")))
            self.buffer_km.setValue(50)
            self.start_retrieval(retry)
        except Exception as e:
            QMessageBox.warning(self,"Check search buffer",str(e))

    def finish(self,result,zoom_results=True):
        self.progress.setValue(100)
        project=QgsProject.instance()
        group=project.layerTreeRoot().insertGroup(0,"SeismoGIS | "+Path(result["outdir"]).name) if result["layers"] or result["rasters"] else None
        labels={"earthquakes_original":"Earthquakes • original catalogues",
                "esm_recorded_ground_motion":"ESM • station records","shakemap_station_records":"ShakeMap • station records"}
        def register(layer,abstract):
            if not layer.isValid():self.log.appendPlainText("Failed to load: "+layer.name());return None
            meta=layer.metadata();meta.setTitle(layer.name());meta.setAbstract(abstract+"\nSources: "+str(Path(result["outdir"])/"SeismoGIS_sources.json"));layer.setMetadata(meta)
            project.addMapLayer(layer,False);return group.addLayer(layer)
        visible_earthquakes=None
        for name in result["layers"]:
            lyr=QgsVectorLayer(result["gpkg"]+"|layername="+name,labels.get(name,name),"ogr")
            if lyr.isValid():
                if name.startswith("earthquakes"):
                    self.style_magnitudes(lyr)
                    # Always load a static point layer, even in a time-enabled project.
                    lyr.temporalProperties().setIsActive(False)
                elif lyr.fields().indexFromName("pgv_cm_s")>=0:self.style_points(lyr,"pgv_cm_s",[0.1,1,10,50,10000],["#4475b5","#58b6a4","#f1d264","#f48d4b","#bd2d33"],[2,2.6,3.3,4,5],0)
            node=register(lyr,"Native catalogue records with per-feature agency, reference, retrieval time and units.")
            if node and name=="earthquakes_original":
                node.setItemVisibilityChecked(True)
                visible_earthquakes=lyr
        for entry in result["rasters"]:
            lyr=QgsRasterLayer(entry["path"],entry["name"])
            if lyr.isValid():self.style_raster(lyr,entry)
            node=register(lyr,entry["organization"]+" | "+entry["citation"]+" | "+entry["url"]+" | "+entry["data_type"])
            if node:node.setItemVisibilityChecked(False)
        # Fit only the visible earthquake result, in the map canvas CRS. Respect
        # the user's option and do not change unrelated project temporal settings.
        if visible_earthquakes is not None:
            if zoom_results:
                try:
                    canvas=self.iface.mapCanvas()
                    transform=QgsCoordinateTransform(visible_earthquakes.crs(),canvas.mapSettings().destinationCrs(),project)
                    extent=transform.transformBoundingBox(visible_earthquakes.extent())
                    if extent.isFinite():
                        canvas.zoomToFeatureExtent(extent)
                        canvas.refresh()
                    else:self.log.appendPlainText("Could not zoom: non-finite result extent.")
                except Exception as e:
                    self.log.appendPlainText("Could not zoom to the result: "+str(e))
            self.log.appendPlainText("Earthquake points loaded with magnitude-based symbology.")
            self.log.appendPlainText(f"Visible layer: {visible_earthquakes.name()} ({visible_earthquakes.featureCount():,} records).")
        self.log.appendPlainText(json.dumps(result["counts"],indent=1))
        for log in result["logs"]:
            self.log.appendPlainText(f'{log.get("source")}: {log.get("status")} — '+str(log.get("error",log.get("records",log.get("product","")))))
        self.log.appendPlainText("Source manifest: "+str(Path(result["outdir"])/"SeismoGIS_sources.json"))
        issues=sum(x["status"] in ("failed","limited","unavailable") for x in result["logs"])
        if not result["layers"] and not result["rasters"]:
            self.log.appendPlainText("No data inside the search area. Check the source counts, dates and magnitude, or use a wider search buffer.")
            self.iface.messageBar().pushWarning("SeismoGIS","No data inside the search area. Review the search settings and source log.")
        elif issues:self.iface.messageBar().pushWarning("SeismoGIS",f"Layers loaded; {issues} source/product warnings. See source manifest.")
        else:self.iface.messageBar().pushSuccess("SeismoGIS","Data layers loaded; source manifest saved.")
    def style_magnitudes(self,layer):
        """Apply conventional earthquake size classes, not intensity classes."""
        index=layer.fields().indexFromName("magnitude")
        classes,missing=core.magnitude_display_classes(layer.uniqueValues(index))
        colors=["#6baed6","#41b6c4","#78c679","#f2cc60","#f28e2b","#e34234","#961c39"]
        sizes=[1.4,2.,2.6,3.2,4.,4.8,5.6]
        root=QgsRuleBasedRenderer.Rule(None)
        for i,low,high,inclusive in classes:
            symbol=QgsMarkerSymbol.createSimple({"name":"circle","color":colors[i],"outline_color":"#343a40",
                "outline_width":"0.18","size":str(sizes[i])})
            rule=QgsRuleBasedRenderer.Rule(symbol)
            # A standard class begins exactly at its integer threshold.
            # Only the actual maximum has an inclusive upper boundary.
            op="<=" if inclusive else "<"
            rule.setFilterExpression(f'"magnitude" >= {low!r} AND "magnitude" {op} {high!r}')
            name=core.MAGNITUDE_CLASSES[i][0]
            range_label=(f"M = {low:.15g}" if low==high else
                         f"{low:.15g} ≤ M {'≤' if inclusive else '<'} {high:.15g}")
            rule.setLabel(f"{name} ({range_label})")
            root.appendChild(rule)
        if missing:
            other=QgsRuleBasedRenderer.Rule(QgsMarkerSymbol.createSimple({"name":"circle","color":"#999999","size":"2"}))
            other.setFilterExpression('"magnitude" IS NULL')
            other.setLabel("Missing magnitude")
            root.appendChild(other)
        layer.setRenderer(QgsRuleBasedRenderer(root));layer.triggerRepaint()

    def style_points(self,layer,field,thresholds,colors,sizes,lower):
        root=QgsRuleBasedRenderer.Rule(None)
        for i,(upper,color,size) in enumerate(zip(thresholds,colors,sizes)):
            symbol=QgsMarkerSymbol.createSimple({"name":"circle","color":color,"outline_color":"#343a40","outline_width":"0.18","size":str(size)})
            rule=QgsRuleBasedRenderer.Rule(symbol)
            rule.setFilterExpression(f'"{field}" {">=" if i==0 else ">"} {lower} AND "{field}" <= {upper}')
            rule.setLabel(f"{lower:g} – {upper:g}");root.appendChild(rule);lower=upper
        other=QgsRuleBasedRenderer.Rule(QgsMarkerSymbol.createSimple({"name":"circle","color":"#999999","size":"2"}))
        other.setIsElse(True);other.setLabel("Missing / outside display classes");root.appendChild(other)
        layer.setRenderer(QgsRuleBasedRenderer(root));layer.triggerRepaint()
    def style_raster(self,layer,entry):
        unit=entry.get("units")
        if unit=="m/s": levels=[100,180,360,760,1500,2200]
        elif unit=="g":levels=[0.001,0.01,0.03,0.1,0.3,1]
        elif unit=="cm/s":levels=[0.01,0.1,1,10,50,100]
        elif "MMI" in entry["name"] and entry["data_type"]=="modeled grid":levels=[1,3,5,7,9,10]
        else:return
        colors=["#4267a4","#72aaca","#abdbca","#f9e3a1","#f09353","#aa2330"]
        ramp=QgsColorRampShader(levels[0],levels[-1]);ramp.setColorRampType(QgsColorRampShader.Interpolated)
        ramp.setColorRampItemList([QgsColorRampShader.ColorRampItem(v,QColor(c),str(v)) for v,c in zip(levels,colors)])
        shader=QgsRasterShader(levels[0],levels[-1]);shader.setRasterShaderFunction(ramp)
        layer.setRenderer(QgsSingleBandPseudoColorRenderer(layer.dataProvider(),1,shader));layer.triggerRepaint()

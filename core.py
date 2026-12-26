"""Network and spatial processing; no Qt widgets or project objects used here."""
import csv
import io
import json
import math
import re
import zipfile
from time import perf_counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import requests
import numpy as np
from osgeo import gdal, ogr, osr

USGS = "https://earthquake.usgs.gov/fdsnws/event/1/query"
ESM = "https://esm-db.eu/esmws/flatfile/1/query"
REGISTRY = "https://www.fdsn.org/ws/datacenters/1/query"
ESM_DOI = "https://doi.org/10.13127/esm.3"
PROVIDERS = [
    ("USGS / NEIC", USGS, "USGS Comprehensive Earthquake Catalog (ComCat)", "usgs"),
    ("ISC", "https://www.isc.ac.uk/fdsnws/event/1/query", "International Seismological Centre, ISC Bulletin", "text"),
    ("EMSC", "https://www.seismicportal.eu/fdsnws/event/1/query", "European-Mediterranean Seismological Centre, SeismicPortal", "text"),
    ("GFZ GEOFON", "https://geofon.gfz.de/fdsnws/event/1/query", "GFZ Helmholtz Centre for Geosciences, GEOFON", "text"),
    ("NCEDC", "https://service.ncedc.org/fdsnws/event/1/query", "Northern California Earthquake Data Center", "text"),
    ("SCEDC", "https://service.scedc.caltech.edu/fdsnws/event/1/query", "Southern California Earthquake Data Center", "text"),
]
PAGE = 5000
CATALOG_WINDOW = timedelta(days=366)
MAX_CATALOG_WINDOW = timedelta(days=366*20)
NODATA = -9999.0

class Cancelled(Exception):
    pass

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def check(stop):
    if stop():
        raise Cancelled("Cancelled")

def number(value):
    try:
        v = float(value)
        return v if math.isfinite(v) and v not in (-999, -9999, -99999) else None
    except (ValueError, TypeError):
        return None


# NSF SAGE magnitude descriptions (https://ds.iris.edu/ds/support/faq/52/).
# Use the next integer as the exclusive upper limit, so higher-precision
# catalogue magnitudes (e.g. 3.99) have no gaps between classes.
MAGNITUDE_CLASSES = (
    ("Micro", 3.),
    ("Minor", 4.),
    ("Light", 5.),
    ("Moderate", 6.),
    ("Strong", 7.),
    ("Major", 8.),
    ("Great", None),
)

def magnitude_display_classes(values):
    """Standard classes across the displayed range, 0 (or actual min) to max.

    Return (class index, lower, upper, upper_inclusive) tuples and missing flag.
    Keep the conventional boundaries fixed; clip the display endpoints only.
    """
    from bisect import bisect_right
    low = high = None
    missing = False
    for value in values:
        mag = number(value)
        if mag is None:
            missing = True
            continue
        low = mag if low is None else min(low, mag)
        high = mag if high is None else max(high, mag)
    if low is None:
        return [], missing
    low = min(0., low)
    last = bisect_right([upper for _,upper in MAGNITUDE_CLASSES if upper is not None], high)
    result = []
    for i in range(last + 1):
        upper = high if i == last else MAGNITUDE_CLASSES[i][1]
        result.append((i, low, upper, i == last))
        low = upper
    return result, missing


def utc(value):
    if isinstance(value, (float, int)):
        return datetime.fromtimestamp(value/1000, tz=timezone.utc).isoformat(timespec="milliseconds")
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    except (ValueError, TypeError):
        return None

def get(url, params=None, stop=lambda: False, max_bytes=200_000_000, session=None):
    check(stop)
    # Stream to cap pathological response sizes. TLS verification remains enabled.
    requester = session if session is not None else requests
    with requester.get(url, params=params, timeout=(15, 90), stream=True,
                      headers={"User-Agent": "SeismoGIS/1.0 (QGIS research plugin)"}) as resp:
        if resp.status_code in (204, 404) and params is not None:
            if resp.status_code == 204 or "nodata" in resp.url or "No data" in resp.text[:200]:
                return b"", resp.url
        if not resp.ok:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.url}: {resp.text[:350]}")
        parts, size = [], 0
        for part in resp.iter_content(262144):
            check(stop)
            size += len(part)
            if size > max_bytes:
                raise RuntimeError("Response exceeds safety size limit; narrow your selection")
            parts.append(part)
        return b"".join(parts), resp.url

def discover(stop=lambda: False):
    raw, _ = get(REGISTRY, {"services": "fdsnws-event-1"}, stop)
    providers = []
    existing = {p[1].rstrip("/") for p in PROVIDERS}
    for center in json.loads(raw)["datacenters"]:
        for repo in center.get("repositories", []):
            for service in repo.get("services", []):
                if service.get("name") != "fdsnws-event-1":
                    continue
                url = service.get("url", "").rstrip("/")
                if urlparse(url).scheme not in ("http", "https") or not urlparse(url).netloc:
                    continue
                if not url.endswith("/query"):
                    url += "/query"
                if url in existing or "service.iris.edu" in url:
                    continue
                existing.add(url)
                providers.append((center["name"] + " / " + repo["name"], url,
                                  center.get("fullName", center["name"]), "text"))
    return providers

def bounds_params(b):
    w,s,e,n = b
    return dict(minlongitude=w, minlatitude=s, maxlongitude=e, maxlatitude=n)

def event_record(p, url, ident, lon, lat, dep, mag, time, **extra):
    lon, lat = number(lon), number(lat)
    if lon is None or lat is None or not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("Invalid epicentre coordinates")
    if not ident or not utc(time):
        raise ValueError("Missing event ID or time")
    return dict(event_id=str(ident), longitude=lon, latitude=lat, depth_km=number(dep),
                magnitude=number(mag), origin_utc=utc(time), organization=p[0],
                citation=p[2], query_url=url, retrieved_utc=now(), **extra)

def parse_events(raw, p, url):
    if not raw:
        return []
    out = []
    if p[3] == "usgs":
        features = json.loads(raw)["features"]
        for f in features:
            x = f["properties"]
            lon,lat,dep = f["geometry"]["coordinates"][:3]
            out.append(event_record(p,url,f["id"],lon,lat,dep,x.get("mag"),x.get("time"),
                mag_type=x.get("magType"), agency=x.get("net"), place=x.get("place"),
                event_type=x.get("type"), review_status=x.get("status"), detail_url=x.get("detail"),
                reference_url=x.get("url"), mmi=number(x.get("mmi")), cdi=number(x.get("cdi")),
                tsunami=x.get("tsunami"), significance=number(x.get("sig")), rms=number(x.get("rms")),
                gap_deg=number(x.get("gap")), station_count=number(x.get("nst")), ids=x.get("ids"),
                native_json=json.dumps(x, ensure_ascii=False)))
    else:
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig")), delimiter="|"))
        rows = [r for r in rows if r and any(x.strip() for x in r)]
        if not rows or "eventid" not in rows[0][0].lower():
            raise ValueError("Unexpected FDSN text header")
        for r in rows[1:]:
            if r[0].lstrip().startswith("#"): continue
            if len(r) < 11:
                raise ValueError("Incomplete FDSN event row")
            r += [""] * (14-len(r))
            typ = r[13].strip()
            if typ and "earthquake" not in typ.lower() and "induced" not in typ.lower():
                continue
            out.append(event_record(p,url,r[0],r[3],r[2],r[4],r[10],r[1],
                mag_type=r[9], agency=r[5] or r[7], catalog=r[6], mag_agency=r[11],
                place=r[12], event_type=typ or "not supplied", reference_url=p[1],
                native_json=json.dumps(r, ensure_ascii=False)))
    return out

def query_catalog(provider, cfg, stop, has_shake=False, request_log=None):
    base = dict(bounds_params(cfg["bounds"]), minmagnitude=cfg["minmag"], maxmagnitude=cfg["maxmag"],
                format="geojson" if provider[3]=="usgs" else "text")
    if provider[3] == "usgs":
        base["eventtype"] = "earthquake"
        if has_shake:
            base["producttype"] = "shakemap"
    # Extend sparse date windows; split dense windows as before. Each provider
    # retains its requested 5,000-record page limit and is queried serially.
    # A reusable session avoids repeated connection setup across its requests.
    result = {}
    max_window=MAX_CATALOG_WINDOW
    def interval(start,end,session):
        nonlocal max_window
        check(stop)
        q = dict(base, starttime=start.isoformat(), endtime=end.isoformat(), limit=PAGE)
        try:
            raw,url = get(provider[1],q,stop,session=session)
            if request_log is not None: request_log.append(url)
        except RuntimeError as err:
            message=str(err).lower()
            limit_error=any(x in message for x in ("limit","too many","http 413"))
            wide_range_error=(end-start > CATALOG_WINDOW and
                              any(x in message for x in ("http 400","http 504","http 422")))
            if wide_range_error:
                # Some services reject multi-year intervals. Fall back to the
                # legacy annual maximum for the remainder of this source.
                max_window=CATALOG_WINDOW
            if (limit_error or wide_range_error) and end-start > timedelta(seconds=2):
                mid=start+(end-start)/2
                return interval(start,mid,session)+interval(mid,end,session)
            raise
        # Count before filtering; an apparently full response requires subdividing.
        count = (len(json.loads(raw)["features"]) if provider[3]=="usgs" else
                 len([l for l in raw.splitlines() if l.strip() and not l.lstrip().startswith(b"#")])) if raw else 0
        if count >= PAGE:
            if end-start <= timedelta(seconds=2):
                raise RuntimeError("Too many simultaneous records; query cannot be safely subdivided")
            mid=start+(end-start)/2
            return interval(start,mid,session)+interval(mid,end,session)
        for r in parse_events(raw,provider,url):
            result[r["event_id"]]=r
        return count
    start,end=cfg["start"],cfg["end"]
    window=CATALOG_WINDOW
    with requests.Session() as session:
        while start < end:
            right=min(start+window,end)
            count=interval(start,right,session)
            # Target about 80% of a page, with at most fourfold growth per request.
            # Sparse regional catalogues may span decades in only a few requests.
            factor=min(4.,max(.125,(PAGE*.8)/max(1,count)))
            window=min(max_window,max(timedelta(days=1),window*factor))
            start=right
    return list(result.values())

def parse_esm(raw, url):
    if not raw:
        return []
    sample=raw.decode("utf-8-sig")
    reader=csv.DictReader(io.StringIO(sample),delimiter=";" if ";" in sample.splitlines()[0] else ",")
    out=[]
    for row in reader:
        d={k.lower():v for k,v in row.items() if k}
        lon,lat=number(d.get("st_longitude")),number(d.get("st_latitude"))
        if lon is None or lat is None: continue
        mag_type=next((k for k in ("mw","ml","ms","mb","md","m") if number(d.get(k)) is not None),None)
        out.append(dict(event_id=d.get("esm_event_id"),origin_utc=utc(d.get("event_time")),
            magnitude=number(d.get(mag_type)),mag_type=mag_type,depth_km=number(d.get("ev_depth_km")),
            usgs_event_id=d.get("usgs_event_id"),isc_event_id=d.get("isc_event_id"),emsc_event_id=d.get("emsc_event_id"),
            event_lon=number(d.get("ev_longitude")),event_lat=number(d.get("ev_latitude")),
            station_id=f'{d.get("network_code","")}.{d.get("station_code","")}',
            longitude=lon,latitude=lat,organization="INGV / ORFEUS ESM",agency=d.get("network_code"),
            pgv_cm_s=number(d.get("rotd50_pgv")),quality_class=d.get("quality_class"),
            distance_km=number(d.get("epi_dist")), rupture_dist_km=number(d.get("rup_dist")),
            pgd_cm=number(d.get("rotd50_pgd")),arias_cm_s=number(d.get("rotd50_ia")),duration_s=number(d.get("rotd50_t90")),
            measurement="Recorded RotD50",query_url=url,reference_url=ESM_DOI,
            citation="Engineering Strong Motion Database (ESM), v3.0, INGV / ORFEUS",retrieved_utc=now(),
            native_json=json.dumps(d,ensure_ascii=False)))
    return out

def query_esm(cfg,stop,request_log=None):
    # The published spatial options returned HTTP 400 in live testing. The
    # Use temporal/magnitude filters with local spatial clipping; no depth restriction.
    fields="ESM_event_id,event_time,isc_event_id,usgs_event_id,emsc_event_id,ev_latitude,ev_longitude,ev_depth_km,mw,ml,mb,ms,md,m,network_code,station_code,st_latitude,st_longitude,rotD50_pgv"
    q={"min-magnitude":cfg["minmag"],"max-magnitude":cfg["maxmag"],
       "include-fields":fields}
    out=[]; seen=set(); start=cfg["start"]; end=cfg["end"]; w,s,e,n=cfg["bounds"]
    with requests.Session() as session:
        while start<end:
            right=min(start+timedelta(days=366),end)
            params=dict(q,starttime=start.strftime("%Y-%m-%dT%H:%M:%S"),endtime=right.strftime("%Y-%m-%dT%H:%M:%S"))
            try:
                raw,url=get(ESM,params,stop,session=session)
            except RuntimeError as err:
                if "HTTP 400" not in str(err):raise
                params["include-fields"]="ESM_event_id,network_code,station_code,st_latitude,st_longitude,rotD50_pgv"
                raw,url=get(ESM,params,stop,session=session)
            if request_log is not None:request_log.append(url)
            for r in parse_esm(raw,url):
                if not (w<=r["longitude"]<=e and s<=r["latitude"]<=n): continue
                key=r["native_json"]
                if key not in seen:out.append(r);seen.add(key)
            start=right
    return out

def parse_stations(raw,event,product,url):
    out=[]
    for f in json.loads(raw)["features"]:
        p=f["properties"]
        if p.get("station_type") != "seismic" or not f.get("geometry"):
            continue # do not confuse felt reports with instrument readings
        lon,lat=f["geometry"]["coordinates"][:2]
        out.append(dict(event_id=event["event_id"],origin_utc=event["origin_utc"],magnitude=event["magnitude"],
            station_id=str(f.get("id",p.get("code",""))),longitude=lon,latitude=lat,organization="USGS ShakeMap",
            agency=p.get("source") or p.get("network"),pgv_cm_s=number(p.get("pgv")),mmi=number(p.get("intensity")),
            distance_km=number(p.get("distance")),measurement="ShakeMap station summary; component convention provider-defined",
            product_source=product.get("source"),product_version=product.get("properties",{}).get("version"),
            query_url=url,reference_url=event.get("reference_url"),citation="USGS ShakeMap, stationlist.json",
            retrieved_utc=now(),native_json=json.dumps(p,ensure_ascii=False)))
    return out

def ogr_srs():
    s=osr.SpatialReference(); s.ImportFromEPSG(4326); s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s

def safe_name(s):
    return re.sub(r"[^A-Za-z0-9_-]+","_",str(s))[:100]

def inside(row,aoi):
    point=ogr.Geometry(ogr.wkbPoint); point.AddPoint_2D(row["longitude"],row["latitude"])
    return aoi.Intersects(point)

def clip_records(rows,aoi,stop=lambda:False):
    """Reuse the OGR prepared geometry; exact polygon/hole and boundary semantics."""
    try:
        prepared=aoi.CreatePreparedGeometry()
    except (AttributeError,RuntimeError):
        prepared=None
    test=prepared if prepared is not None else aoi
    minx,maxx,miny,maxy=aoi.GetEnvelope()
    point=ogr.Geometry(ogr.wkbPoint)
    result=[]
    for i,r in enumerate(rows):
        if i%1024==0:check(stop)
        x,y=r["longitude"],r["latitude"]
        if not (minx<=x<=maxx and miny<=y<=maxy):continue
        point.SetPoint_2D(0,x,y)
        if test.Intersects(point):result.append(r)
    return result

# Fixed catalogue schema: never infer columns from provider-specific record order.
# The GeoPackage driver additionally creates its standard FID.
EARTHQUAKE_FIELDS = (
    "longitude", "latitude", "depth_km", "magnitude", "origin_utc",
    "organization", "citation", "retrieved_utc", "mag_type", "agency",
    "place", "event_type", "review_status", "reference_url",
)

def export_field(key):
    """Keep internal identifiers and excluded metrics out of all vector attributes."""
    if key in {"event_id", "ids", "query_url", "detail_url", "native_json", "matched_sources"} or key.endswith("_event_id"):
        return False
    return not any(x in key.lower() for x in ("pga", "vs30", "svel")) and key!="site_class"

def make_gpkg(path,layers,stop=lambda:False):
    ds=ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    if ds is None: raise RuntimeError("Could not create GeoPackage")
    real_fields={"longitude","latitude","depth_km","magnitude","mmi","cdi","significance","rms","gap_deg","station_count","tsunami",
        "pgv_cm_s","distance_km","event_lon","event_lat","rupture_dist_km","pgd_cm","arias_cm_s","duration_s"}
    datetime_fields={"origin_utc","retrieved_utc"}
    for name,rows in layers.items():
        if not rows: continue
        if name == "earthquakes_original":
            keys=list(EARTHQUAKE_FIELDS)
        else:
            keys=list(dict.fromkeys(k for row in rows for k in row if export_field(k) and k!="reference_url"))
            keys.append("reference_url")
        key_set=set(keys)
        layer=ds.CreateLayer(name,ogr_srs(),ogr.wkbPoint)
        for k in keys:
            field_type=ogr.OFTDateTime if k in datetime_fields else ogr.OFTReal if k in real_fields else ogr.OFTString
            layer.CreateField(ogr.FieldDefn(k,field_type))
        layer.StartTransaction()
        definition=layer.GetLayerDefn()
        field_indexes={k:definition.GetFieldIndex(k) for k in keys}
        for i,row in enumerate(rows):
            if i%1024==0:check(stop)
            f=ogr.Feature(definition)
            for k,v in row.items():
                if k not in key_set or v is None:
                    continue
                if k in datetime_fields:
                    normalized=utc(v)
                    if normalized is None:
                        continue
                    dt=datetime.fromisoformat(normalized)
                    # OGR timezone flag 100 is UTC; preserve milliseconds in the GeoPackage.
                    f.SetField(field_indexes[k],dt.year,dt.month,dt.day,dt.hour,dt.minute,
                               dt.second+dt.microsecond/1_000_000,100)
                else:
                    f.SetField(field_indexes[k],float(v) if k in real_fields else str(v))
            p=ogr.Geometry(ogr.wkbPoint); p.AddPoint_2D(row["longitude"],row["latitude"]); f.SetGeometry(p)
            if layer.CreateFeature(f)!=0: raise RuntimeError("Could not write GeoPackage feature")
        layer.CommitTransaction()
    ds=None

def get_content(product,filename,stop):
    for k,obj in product.get("contents",{}).items():
        if k.rsplit("/",1)[-1] in (filename,filename+".zip"):
            raw,url=get(obj["url"],stop=stop)
            if k.endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    candidates=[n for n in z.namelist() if n.rsplit("/",1)[-1]==filename]
                    if not candidates or z.getinfo(candidates[0]).file_size>200_000_000: raise ValueError("Unexpected ShakeMap archive")
                    raw=z.read(candidates[0])
            return raw,url
    return None,None

def grid_arrays(raw):
    root=ET.fromstring(raw)
    def tag(el): return el.tag.split("}")[-1]
    fields={e.attrib["name"].upper():(int(e.attrib["index"])-1,e.attrib.get("units",""))
            for e in root.iter() if tag(e)=="grid_field"}
    spec=next(e.attrib for e in root.iter() if tag(e)=="grid_specification")
    data=next(e.text for e in root.iter() if tag(e)=="grid_data")
    nx,ny=int(spec["nlon"]),int(spec["nlat"])
    if nx<2 or ny<2 or nx*ny>20_000_000: raise ValueError("Invalid or oversized ShakeMap grid")
    cols=max(i for i,_ in fields.values())+1
    v=np.fromstring(data,sep=" ")
    if v.size!=nx*ny*cols: raise ValueError("ShakeMap rows/columns mismatch")
    v=v.reshape(-1,cols)
    west,east,south,north=[float(spec[k]) for k in ("lon_min","lon_max","lat_min","lat_max")]
    if east<=west or north<=south: raise ValueError("Antimeridian or invalid ShakeMap grid")
    dx,dy=(east-west)/(nx-1),(north-south)/(ny-1)
    ix=np.rint((v[:,fields["LON"][0]]-west)/dx).astype(int)
    iy=np.rint((north-v[:,fields["LAT"][0]])/dy).astype(int)
    if np.any(ix<0) or np.any(ix>=nx) or np.any(iy<0) or np.any(iy>=ny) or np.unique(iy*nx+ix).size!=nx*ny:
        raise ValueError("ShakeMap coordinate alignment failed")
    if np.max(np.abs(v[:,fields["LON"][0]]-(west+dx*ix)))>max(dx*0.1,0.0002) or np.max(np.abs(v[:,fields["LAT"][0]]-(north-dy*iy)))>max(dy*0.1,0.0002):
        raise ValueError("ShakeMap cells do not align with declared grid")
    return fields,v,ix,iy,nx,ny,(west-dx/2,dx,0,north+dy/2,0,-dy)

def create_grid_rasters(raw,outdir,event_id,product,url,cutline,uncertainty=False):
    fields,v,ix,iy,nx,ny,gt=grid_arrays(raw)
    results=[]
    for name,(i,units) in fields.items():
        if name in ("LAT","LON"): continue
        # Do not export PGA/Vs30 grids or their uncertainties in this revision.
        if any(metric in name for metric in ("PGA","VS30","SVEL")): continue
        if not uncertainty and name not in ("PGV","MMI") and not name.startswith("PSA"): continue
        arr=np.full((ny,nx),NODATA,dtype=np.float32); values=v[:,i].copy()
        values[~np.isfinite(values)]=NODATA
        valid=values!=NODATA
        if not uncertainty and name.startswith("PSA") and units.lower() in ("%g","pctg","percentg"):
            values[valid]/=100; units="g"
        arr[iy,ix]=values
        label=("Uncertainty_" if uncertainty else "")+name
        path=outdir/(safe_name(event_id+"_"+label)+".tif")
        ds=gdal.GetDriverByName("MEM").Create("",nx,ny,1,gdal.GDT_Float32)
        ds.SetGeoTransform(gt); ds.SetProjection(ogr_srs().ExportToWkt())
        band=ds.GetRasterBand(1); band.WriteArray(arr); band.SetNoDataValue(NODATA); band.SetUnitType(units)
        # Keep native pixel grid and extent; mask outside AOI, then trim only fully outside grid edges by retaining full extent.
        masked=gdal.Warp(str(path),ds,format="GTiff",cutlineDSName=str(cutline),
                         outputBounds=(gt[0],gt[3]+ny*gt[5],gt[0]+nx*gt[1],gt[3]),width=nx,height=ny,
                         dstNodata=NODATA,resampleAlg="near",creationOptions=["COMPRESS=DEFLATE","TILED=YES"])
        if masked is None: raise RuntimeError("ShakeMap raster export failed")
        masked.SetMetadata({"ORGANIZATION":"USGS ShakeMap","EVENT_ID":event_id,"PRODUCT_SOURCE":str(product.get("source","")),
                            "PRODUCT_VERSION":str(product.get("properties",{}).get("version","")),"SOURCE_URL":url,
                            "RETRIEVED_UTC":now(),"DATA_TYPE":"model uncertainty" if uncertainty else "ShakeMap modeled grid"})
        masked.GetRasterBand(1).SetUnitType(units); masked=None
        results.append(dict(path=str(path),name=event_id+" • "+label+" ("+units+")",organization="USGS ShakeMap",url=url,
                            event_id=event_id,parameter=name,
                            citation="USGS ShakeMap "+event_id,product_source=product.get("source"),product_version=product.get("properties",{}).get("version"),units=units,data_type="model uncertainty" if uncertainty else "modeled grid"))
    return results

def write_cutline(path,wkt):
    ds=ogr.GetDriverByName("GeoJSON").CreateDataSource(str(path))
    layer=ds.CreateLayer("aoi",ogr_srs(),ogr.wkbUnknown)
    f=ogr.Feature(layer.GetLayerDefn()); f.SetGeometry(ogr.CreateGeometryFromWkt(wkt)); layer.CreateFeature(f); ds=None

def run(cfg,stop=lambda:False,progress=lambda v:None,status=lambda message:None):
    started=perf_counter()
    out=Path(cfg["outdir"]); out.mkdir(parents=True,exist_ok=False)
    aoi=ogr.CreateGeometryFromWkt(cfg["aoi_wkt"])
    cutline=out/"AOI.geojson"; write_cutline(cutline,cfg["aoi_wkt"])
    if cfg.get("search_buffer_km",0)>0 and cfg.get("original_aoi_wkt"):
        write_cutline(out/"AOI_original.geojson",cfg["original_aoi_wkt"])
    logs=[]; raw=[]; stations=[]; rasters=[]; layers={}
    request_urls={}
    def remember_requests(records):
        for r in records:
            if r.get("query_url"):
                request_urls.setdefault(r["organization"],set()).add(r["query_url"])
    providers=cfg["providers"]
    def timed(fn,*args):
        start=perf_counter()
        urls=[]
        return fn(*args,request_log=urls),perf_counter()-start,urls
    # Each source is independent; keep the pool bounded and run ESM concurrently
    # when explicitly selected. OGR clipping/output remain on this task's thread.
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures={pool.submit(timed,query_catalog,p,cfg,stop):(p[0],False) for p in providers}
        if cfg["esm"]:
            futures[pool.submit(timed,query_esm,cfg,stop)]=("ESM",True)
        status("Retrieving "+str(len(futures))+" selected catalogue/station sources in parallel.")
        for i,future in enumerate(as_completed(futures)):
            org,is_esm=futures[future]
            try:
                rows,elapsed,urls=future.result()
                received=len(rows)
                if urls:request_urls.setdefault(org,set()).update(urls)
                rows=clip_records(rows,aoi,stop)
                remember_requests(rows)
                (stations if is_esm else raw).extend(rows)
                log={"source":org,"status":"success","records":len(rows),"records_before_aoi_clip":received,
                     "excluded_by_aoi":received-len(rows),"request_seconds":round(elapsed,2)}
                if is_esm:log["note"]="Expanded metadata requested; if server rejects it, verified minimum fields are used."
                logs.append(log)
                status(f"{org}: {len(rows):,} inside search area / {received:,} retrieved records in {elapsed:.1f} s.")
            except Cancelled: raise
            except Exception as e:
                logs.append({"source":org,"status":"failed","error":str(e)})
                status(f"{org}: failed — {e}")
            progress(55*(i+1)/max(1,len(futures)))
    check(stop)
    progress(55)
    if cfg["shake"]:
        try:
            # Search separately for ShakeMap availability. Cap explicitly; report omissions.
            status("Discovering selected USGS ShakeMap products…")
            urls=[]
            fetched_events=query_catalog(PROVIDERS[0],cfg,stop,True,request_log=urls)
            if urls:request_urls.setdefault("USGS ShakeMap discovery",set()).update(urls)
            events=clip_records(fetched_events,aoi,stop)
            remember_requests(events)
            events.sort(key=lambda r:r["magnitude"] if r["magnitude"] is not None else -99,reverse=True)
            selected=events[:cfg["shake_max"]]
            logs.append({"source":"USGS ShakeMap discovery","status":"limited" if len(events)>len(selected) else "success",
                         "eligible_events":len(events),"selected_events":len(selected),"selection":"largest reported magnitude first"})
            for j,event in enumerate(selected):
                check(stop)
                status(f"ShakeMap {j+1}/{len(selected)}: {event['event_id']}")
                try:
                    detail,durl=get(USGS,{"eventid":event["event_id"],"format":"geojson"},stop)
                    products=json.loads(detail)["properties"].get("products",{}).get("shakemap",[])
                    products=[p for p in products if p.get("status")!="DELETE"]
                    if not products: raise ValueError("No current ShakeMap product")
                    product=max(products,key=lambda p:(p.get("preferredWeight",0),p.get("updateTime",0)))
                    for filename in ("stationlist.json","grid.xml","uncertainty.xml"):
                        try:
                            data,url=get_content(product,filename,stop)
                            if data is None:
                                logs.append({"source":"USGS ShakeMap "+event["event_id"],"status":"unavailable","product":filename}); continue
                            if cfg["keep_raw"]: (out/(safe_name(event["event_id"])+"_"+filename)).write_bytes(data)
                            if filename=="stationlist.json":
                                count=len(stations)
                                station_rows=clip_records(parse_stations(data,event,product,url),aoi,stop)
                                remember_requests(station_rows)
                                stations.extend(station_rows)
                                logs.append({"source":"USGS ShakeMap "+event["event_id"],"status":"success","product":filename,"records":len(stations)-count})
                            else:
                                rr=create_grid_rasters(data,out,event["event_id"],product,url,cutline,filename=="uncertainty.xml")
                                rasters.extend(rr)
                                logs.append({"source":"USGS ShakeMap "+event["event_id"],"status":"success","product":filename,"rasters":len(rr)})
                        except Cancelled: raise
                        except Exception as e: logs.append({"source":"USGS ShakeMap "+event["event_id"],"status":"failed","product":filename,"error":str(e)})
                except Cancelled: raise
                except Exception as e: logs.append({"source":"USGS ShakeMap "+event["event_id"],"status":"failed","error":str(e)})
                progress(55+30*(j+1)/max(1,len(selected)))
        except Cancelled: raise
        except Exception as e: logs.append({"source":"USGS ShakeMap discovery","status":"failed","error":str(e)})
    check(stop)
    progress(85)
    if raw:
        layers["earthquakes_original"]=raw
    if stations:
        for org,name in [("USGS ShakeMap","shakemap_station_records"),("INGV / ORFEUS ESM","esm_recorded_ground_motion")]:
            rec=[r for r in stations if r["organization"]==org]
            if rec: layers[name]=rec
    if providers and not raw:
        status("No earthquake epicentres inside the search area. Review the retrieved/inside-area counts and search bounds.")
    gpkg=out/"SeismoGIS.gpkg"
    progress(90)
    if layers:
        status("Writing GeoPackage layers…")
        make_gpkg(gpkg,layers,stop)
    check(stop)
    check(stop)
    manifest={"retrieved_utc":now(),"configuration":{k:str(v) if isinstance(v,datetime) else v for k,v in cfg.items()},
              "elapsed_seconds":round(perf_counter()-started,2),
              "provider_results":logs,"vector_layers":{k:len(v) for k,v in layers.items()},"rasters":rasters,
              "request_urls":{k:sorted(v) for k,v in request_urls.items()},
              "notes":["Vector coordinates EPSG:4326; reported magnitude types preserved.",
                       "AOI.geojson is the effective search area. If buffered, AOI_original.geojson preserves the original study area.",
                       "No plugin-imposed earthquake depth limits; source-reported depths are retained.",
                       "ESM records selected by station location; ShakeMaps selected by epicentre.",
                       "Original earthquake records are retained without cross-catalogue matching; reference_url is the last point attribute.",
                       "PGA and Vs30 are not extracted in this revision; optional unmodified provider files may contain additional source parameters.",
                       "Event identifiers, query URLs, raw JSON and matched-source lists are omitted from vector attributes; original reference fields remain.",
                       "A successful query does not guarantee complete historical earthquake detection."]}
    (out/"SeismoGIS_sources.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding="utf-8")
    status(f"Finished in {perf_counter()-started:.1f} s. Loading layers into QGIS…")
    progress(100)
    return {"gpkg":str(gpkg),"layers":list(layers),"counts":manifest["vector_layers"],"rasters":rasters,"logs":logs,"outdir":str(out)}

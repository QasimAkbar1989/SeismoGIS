# SeismoGIS V1
**By Dr. Eng. Ahmad Qasim Akbar**

A QGIS 3 plugin for catalogued earthquakes and optional strong-motion data. This revision
includes optimized catalogue retrieval, a simplified attribute table, and no PGA/Vs30 extraction.

## About and methodological workflow

The Plugin Manager includes the expanded description and key features. Open the
**About & Workflow** tab in the plugin to view the same description and the
scientific workflow diagram. The vector artwork is also included as
`workflow.svg` in the archive.

![SeismoGIS V1 methodological workflow](workflow.svg)

## Installation
1. Open QGIS → Plugins → Manage and Install Plugins → Install from ZIP.
2. Select SeismoGIS_V1.zip, install, and enable SeismoGIS V1.
3. Click the SeismoGIS toolbar icon or Plugins → SeismoGIS → SeismoGIS V1.
4. Choose the current map extent, an entire polygon layer, selected polygon features, or Worldwide.
5. Optionally set a search buffer in kilometres, then set dates, magnitude and catalogue checkboxes. No earthquake depth filter is applied. Optional ESM and ShakeMap sources are in the Ground motion tab and are unchecked by default.
6. Click Retrieve & add to QGIS. Outputs are persistent in a new timestamped folder under the chosen output directory.
QGIS Python needs requests, NumPy and GDAL/OGR (normally bundled with QGIS).

## Search area and surrounding earthquakes

- A search buffer of **0 km** preserves the exact selected area. Use a positive
  distance (0–500 km) to include earthquakes in the surrounding region.
- The buffer is calculated in a local azimuthal equidistant projection and
  converted back to WGS 84. It is an approximate metric buffer for local or
  regional study areas (up to 30° in each dimension), not a seismic hazard radius.
- When all selected earthquake catalogues succeed but no epicentres fall inside
  the exact area, the plugin offers a new search with a 50 km buffer. It does not
  change the original search unless the user accepts. Date and magnitude ranges
  and selected providers are retained.
- The manifest distinguishes parsed, deduplicated provider records before AOI
  clipping from points inside the search area, and records successful query
  URLs even for empty responses. Both the original and expanded WGS 84 bounds
  are recorded. With buffering, AOI_original.geojson preserves the study area;
  AOI.geojson is the actual search area. Empty searches do not create empty
  layer groups or GeoPackages.

## Faster catalogue retrieval
- Catalogues from different providers run concurrently (up to six source workers).
  Selecting optional ESM also runs its independent query in that pool.
- Catalogue queries begin with one-year windows. Sparse catalogues expand to
  larger intervals (up to 20 years), while full 5,000-record responses are split
  into smaller time windows until they fit. Services rejecting multi-year intervals
  fall back to the original annual maximum. No events are deliberately sampled out;
  undocumented provider limits and catalogue coverage remain limitations.
- HTTP connections are reused within catalogue and ESM queries. Exact AOI clipping
  uses OGR prepared geometry when available, preserving holes and boundaries.
- The GUI displays source completion, counts, retrieval times, optional ShakeMap
  processing and GeoPackage writing. The source manifest records elapsed
  time and per-source retrieval timings. The network timeout and error handling
  remain in place; unavailable servers can still delay a request.
- Ground-motion downloads are **off by default** for fast earthquake-only workflows.
  Re-enable ESM or ShakeMap explicitly when those data are needed. All other
  default catalogue selections and depth handling remain unchanged. No cache of old earthquake records is used.

## Earthquake attribute table
The original catalogue has exactly the following fields in this order,
in addition to the GeoPackage-generated FID:

| Field | Description |
|---|---|
| longitude | Epicentre longitude (decimal degrees, WGS 84) |
| latitude | Epicentre latitude (decimal degrees, WGS 84) |
| depth_km | Reported depth (km) |
| magnitude | Reported magnitude |
| origin_utc | Origin time (UTC, native DateTime with millisecond precision where supplied) |
| organization | Source catalogue |
| citation | Source citation |
| retrieved_utc | Retrieval time (UTC, native DateTime) |
| mag_type | Reported magnitude scale |
| agency | Reporting agency |
| place | Reported location |
| event_type | Reported event type |
| review_status | Provider review status, if available |
| reference_url | Source reference (last field) |

The schema is fixed even if the first responding provider changes. Unavailable fields
remain NULL. Additional catalogue attributes (including MMI, CDI, tsunami, significance,
RMS, azimuthal gap, station count, catalog, magnitude agency and source count) are not
exported in the earthquake attribute tables. Event identifiers, query/detail URLs,
native JSON and matched-source lists remain excluded. Internal identifiers are retained where needed for retrieval.

No minimum or maximum depth is sent to FDSN/USGS, ShakeMap discovery or ESM.
The depth_km attribute is preserved as supplied, including negative values and NULL
when unavailable (standard missing-value sentinels map to NULL). Source-specific
defaults and catalogue coverage still apply.

## Earthquake map display
New earthquake layers are static point layers styled by magnitude, with no
time-based rendering restrictions or animation controls. The date-range search
filters and the native UTC DateTime attributes origin_utc and retrieved_utc
remain available as ordinary attributes. The Zoom to retrieved earthquake points
option fits the visible result extent, and is checked by default. All original
records are retained without cross-catalogue matching. The original earthquake point layer is visible by default. The legend follows the widely used descriptive magnitude categories documented by
[NSF SAGE](https://ds.iris.edu/ds/support/faq/52/how-do-i-interpret-magnitudes-and-magnitude-types/)
and the [Alaska Earthquake Center](https://earthquake.alaska.edu/earthquake-magnitude-classes):

| Class | Magnitude range |
|---|---|
| Micro | M < 3 |
| Minor | 3 ≤ M < 4 |
| Light | 4 ≤ M < 5 |
| Moderate | 5 ≤ M < 6 |
| Strong | 6 ≤ M < 7 |
| Major | 7 ≤ M < 8 |
| Great | M ≥ 8 |

Class boundaries are fixed and cover all decimal magnitudes without gaps.
Only the outer display endpoints are clipped: 0 (or the actual minimum
if negative) through the actual maximum. Empty intervals within that range
remain visible to show the full scale; missing magnitude appears only when
needed. Colours and symbol sizes are SeismoGIS cartographic choices,
consistent between extractions. These categories describe reported earthquake
size, not shaking intensity or damage (which depend on local conditions).
See [USGS magnitude and intensity](https://www.usgs.gov/programs/earthquake-hazards/earthquake-magnitude-energy-release-and-shaking-intensity).
Different native magnitude types are retained and are not homogenized.
The legend is set at load time; reclassify if the dataset is subsequently edited.

This update does not alter older layers already in the QGIS project. Re-add an
existing GeoPackage as a new layer if necessary to remove old display settings.
Features at the same or very nearby coordinates may overlap on the map.
No records are hidden by temporal filtering on newly loaded earthquake layers.

## Optional ground-motion outputs
- ESM records and ShakeMap station records retain PGV and other available non-excluded
  station attributes.
- ShakeMap rasters retain PGV, MMI, available spectral acceleration periods and associated
  uncertainty products. Use the QGIS Layers panel to enable rasters.
- PGA and Vs30 are not extracted into any vector attributes, raster products, or dedicated
  layers. The corresponding GUI controls and independent Vs30 model download have been
  removed.
- The existing option to retain unmodified provider ShakeMap XML/JSON files remains
  available. Those original source files may contain additional parameters not exported
  in this revision.

The source manifest (SeismoGIS_sources.json) documents status, filters, layer counts,
provider request URLs, provenance and references. All vector outputs are in SeismoGIS.gpkg.

## Providers
Core event catalogue endpoints:
- USGS / NEIC (ComCat): https://earthquake.usgs.gov/fdsnws/event/1/
- ISC Bulletin: https://www.isc.ac.uk/iscbulletin/ and https://www.isc.ac.uk/fdsnws/event/1/
- EMSC: https://www.seismicportal.eu/fdsnws/event/1/
- GFZ GEOFON: https://geofon.gfz.de/fdsnws/event/1/
- NCEDC: https://service.ncedc.org/fdsnws/event/1/
- SCEDC: https://service.scedc.caltech.edu/fdsnws/event/1/
- Additional FDSN event services can be discovered via https://www.fdsn.org/ws/datacenters/1/query or entered manually. Registry discovery is not proof every service is public or implements every filter.
- USGS ShakeMap: https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson_detail.php
- ESM v3.0: Engineering Strong Motion Database, INGV / ORFEUS Strong-Motion SMC, https://doi.org/10.13127/esm.3. Service: https://esm-db.eu/esmws/flatfile/1/

## Scientific considerations
- Epicentre geometry is not station geometry. ShakeMap grids are event-specific modeled estimates constrained by available data; they are not probabilistic hazard maps or design ground motions.
- The ESM service's advertised spatial station filters returned an error during earlier testing. Queries use event time and magnitude, followed by exact AOI filtering of station locations. Expanded fields fall back to a smaller schema when rejected. The actual field request is recorded in the source manifest.
- Historical coverage and detection thresholds differ; no query can guarantee all earthquakes or all possible open databases. Each provider's unavailable/failed/limited status is recorded. Some FDSN services may impose additional undocumented limits. Queries reaching the requested page size are split in time; use smaller date/area ranges to cross-check completeness. Registry-discovered endpoints are best-effort FDSN text services; not every one was live-tested.
- Exact AOI polygons in WGS 84, including holes, are used for point clipping. For AOIs crossing the antimeridian, split into two separate runs. ShakeMaps are selected by epicentre inside AOI, not by all possible shaking footprints from external events.
- When ShakeMap is enabled, by default a maximum of five products are downloaded, largest reported magnitude first. Adjust this explicitly; missing availability and a binding cap are logged. Grid coordinates are validated, pixel centers converted to GDAL pixel edges, and areas outside AOI masked. Uncertainty units are retained as reported (do not interpret ln(g) standard deviations as acceleration).
- Cross-catalogue event matching is no longer performed. Multiple providers may report the same earthquake; use the original records with their organization and reference fields. Reported magnitude scales are preserved without homogenization.
- No waveform download or calculation of new ground motion is performed. Additional regional strong-motion services require separate adapters; this is a V1 research data retrieval tool, not an operational warning system.

## Verification notes

Internal package version 1.0.0 (display name remains SeismoGIS V1).
The default run creates original earthquake points only, with no cross-catalogue
matching, time animation, magnitude interpolation, density surface or
cross-validation. Optional source-supplied ground motion products remain off by
default. Previously generated results and layers are not deleted or modified;
run a new extraction after installing this version.

All 17 offline tests passed for 1.0.0, including a test that two source
organisations reporting the same origin time and epicentre retain two separate
records and references without generating extra rasters. A headless QGIS test
verified the four GUI tabs, inactive temporal display, and default-disabled
ground-motion downloads. A live USGS query for the supplied Kabul study area
with its 50 km buffer and original filters returned 15 earthquake records and
loaded one visible original catalogue layer, styled by magnitude, with no
generated rasters. The 1.0.0 legend was also tested in headless QGIS 3.40.6 on the saved
15-point GeoPackage and on synthetic boundary, negative, zero, null and
empty cases; every record matched exactly one display rule. Windows
installation and live retrieval were not retested for the legend-only change.

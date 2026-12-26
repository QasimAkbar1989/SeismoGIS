# SeismoGIS V1

**Version:** 1.0.0  
**Developer:** Dr. Eng. Ahmad Qasim Akbar  
**Platform:** QGIS 3.28 or later | Python

![SeismoGIS icon](icon.svg)

## Overview

SeismoGIS is a Python-based QGIS plugin developed to retrieve, integrate and visualize earthquake catalogue records from multiple international and regional seismic data providers. It is intended for geospatial analysis, seismicity assessment, engineering geology and disaster risk reduction research.

The plugin allows users to define a study area, select a time period and magnitude range, retrieve earthquake records directly from selected data services, and load the resulting point layer into QGIS. Each record retains its source organization, original reported magnitude type and reference information to support transparent scientific use.

## Key features

- Retrieval from six built-in earthquake catalogues, with discovery of additional FDSN-compatible event services and an option to add custom endpoints.
- Spatial filtering by current map extent, polygon layer, selected polygon features or worldwide coverage, with an optional search buffer for local and regional studies.
- User-defined date and magnitude ranges.
- Parallel requests and adaptive time-window subdivision for large catalogue searches.
- Preservation of original provider records, without cross-catalogue event matching or magnitude homogenization.
- Automatic GeoPackage point-layer creation and standardized magnitude symbology.
- Native UTC date-time attributes and per-record source information.
- Optional retrieval of available strong-motion station records and source-supplied USGS ShakeMap products.
- A source manifest recording search parameters, retrieval statistics and provider status.

## Methodological workflow

![SeismoGIS methodological workflow](workflow.svg)

1. Define the study area, search period and magnitude range.
2. Select the earthquake catalogue providers.
3. Retrieve records in parallel through their event services.
4. Parse the source responses and spatially filter the original earthquake records.
5. Write the GeoPackage and source manifest.
6. Load the point layer into QGIS and apply magnitude-based symbology.

## Supported earthquake data sources

| Catalogue | Coverage / role |
| --- | --- |
| [USGS / NEIC — ComCat](https://earthquake.usgs.gov/fdsnws/event/1/) | International catalogue |
| [ISC Bulletin](https://www.isc.ac.uk/iscbulletin/) | International catalogue compiled from contributing seismic agencies |
| [EMSC — SeismicPortal](https://www.seismicportal.eu/) | International and regional seismicity |
| [GFZ — GEOFON](https://geofon.gfz.de/) | International seismic monitoring and catalogue |
| [NCEDC](https://service.ncedc.org/fdsnws/event/1/) | Northern California |
| [SCEDC](https://service.scedc.caltech.edu/fdsnws/event/1/) | Southern California |
| [FDSN data centre registry](https://www.fdsn.org/datacenters/) | Discovery of additional registered event services |

Additional optional products are available from the [Engineering Strong Motion Database (ESM)](https://esm-db.eu/) and [USGS ShakeMap](https://earthquake.usgs.gov/data/shakemap/). These downloads are disabled by default.

Discovery of a service does not guarantee that it is accessible, implements all requested filters or provides complete regional coverage.

## Earthquake magnitude classification

SeismoGIS uses conventional descriptive earthquake size classes consistent with the classification documented by NSF SAGE and the Alaska Earthquake Center.

| Class | Magnitude range |
| --- | --- |
| Micro | M < 3.0 |
| Minor | 3.0 ≤ M < 4.0 |
| Light | 4.0 ≤ M < 5.0 |
| Moderate | 5.0 ≤ M < 6.0 |
| Strong | 6.0 ≤ M < 7.0 |
| Major | 7.0 ≤ M < 8.0 |
| Great | M ≥ 8.0 |

The class boundaries remain fixed across datasets. Colours and marker sizes are selected for cartographic visualization. The legend spans from zero (or the observed minimum if negative) to the observed maximum; it does not introduce arbitrary upper limits. Magnitudes are used as supplied by the source, without conversion between magnitude types.

Magnitude describes earthquake size, not local ground-shaking intensity or structural damage.

## Requirements

- QGIS 3.28 or later (minimum version declared in the plugin metadata).
- QGIS Python environment with `requests`, NumPy and GDAL/OGR available.
- Internet connection to access the selected catalogue services.

## Installation

1. Open the **Releases** section of this repository, once a release has been published, and download the installable `SeismoGIS_V1.zip` asset.
2. In QGIS, open **Plugins → Manage and Install Plugins → Install from ZIP**.
3. Select the downloaded ZIP and install the plugin.
4. Enable SeismoGIS V1 and open it from the toolbar or the Plugins menu.

Use the installable release asset rather than GitHub's automatically generated source archive.

## Usage

1. Open SeismoGIS V1.
2. Select the study area and optionally specify a search buffer in kilometres.
3. Set the start date, end date and magnitude limits.
4. Open the **Catalogues** tab and check the sources required for the study. Use **Discover FDSN providers** to add available registered services.
5. Select an output directory.
6. Click **Retrieve & add to QGIS**.
7. Review the loaded earthquake layer and the source-status log. Check the source manifest before using the data for scientific analysis.

## Outputs and data provenance

Each successful run writes its outputs to a timestamped results directory.

| Output | Description |
| --- | --- |
| `SeismoGIS.gpkg` | GeoPackage containing the original earthquake records and any enabled station layers |
| `SeismoGIS_sources.json` | Search parameters, data providers, retrieval status, source URLs and record counts |
| `AOI.geojson` | Actual search area in WGS 84 |
| `AOI_original.geojson` | Original study area, when a positive buffer is used |

Optional ground-motion products may create additional files. The earthquake point layer contains the following attributes (in addition to the GeoPackage feature ID):

| Field | Description |
| --- | --- |
| `longitude`, `latitude` | Epicentre coordinates (decimal degrees, WGS 84) |
| `depth_km` | Reported depth in kilometres |
| `magnitude`, `mag_type` | Reported magnitude and magnitude type |
| `origin_utc` | Event origin date and time (UTC) |
| `organization`, `agency` | Data provider and reporting agency |
| `citation`, `reference_url` | Source citation and reference link |
| `retrieved_utc` | Retrieval date and time (UTC) |
| `place`, `event_type`, `review_status` | Source-supplied descriptive metadata |

Unavailable values remain NULL. The same earthquake may appear in more than one provider catalogue. Consequently, the total number of retrieved records must not be interpreted as the number of unique earthquake events.

## Scientific considerations and limitations

- Catalogue completeness varies by region, time period, magnitude and seismic-network coverage. SeismoGIS does not guarantee that every earthquake or every open database is included.
- Services may fail, impose undocumented limits or return incomplete responses. Check the manifest for failures and use smaller time or spatial windows to verify results where necessary.
- **Known issue:** an ISC FDSN response containing an incomplete event row can cause the ISC retrieval to fail in this version. Records from other successful providers remain available. Treat such a result as incomplete.
- Different reported magnitude types are not directly interchangeable. For quantitative seismic hazard or frequency–magnitude studies, the user should assess magnitude homogenization, duplicate events and catalogue completeness independently.
- Source-supplied ShakeMap products are event-specific observations or model estimates, not probabilistic seismic hazard maps. PGA and Vs30 are not extracted into the plugin's output layers.
- The minimum supported QGIS version is declared as 3.28; regression tests and headless visualization checks were conducted with QGIS 3.40.6. Live retrieval has not been verified for every discovered service or every operating system.

SeismoGIS is a research data retrieval and visualization tool, not an earthquake prediction, early warning or engineering design system.

## Project structure

The source files and images are located directly in the repository root:

```text
SeismoGIS (repository root)
├── __init__.py
├── core.py
├── plugin.py
├── metadata.txt
├── icon.svg
├── workflow.svg
├── README.md
└── LICENSE
```

The installable plugin ZIP also includes `tests/test_core.py`. To run the regression tests from the directory containing the extracted `SeismoGIS` folder, using an environment with the required QGIS Python dependencies:

```bash
python -m unittest discover SeismoGIS/tests
```

## Scientific references

- [FDSN Data Center Registry](https://www.fdsn.org/datacenters/)
- [USGS Comprehensive Earthquake Catalog](https://earthquake.usgs.gov/data/comcat/)
- [International Seismological Centre — ISC Bulletin](https://www.isc.ac.uk/iscbulletin/)
- [NSF SAGE — Interpretation of magnitudes and magnitude types](https://ds.iris.edu/ds/support/faq/52/how-do-i-interpret-magnitudes-and-magnitude-types/)
- [Alaska Earthquake Center — Earthquake magnitude classes](https://earthquake.alaska.edu/earthquake-magnitude-classes)
- [USGS — Earthquake magnitude, energy release and shaking intensity](https://www.usgs.gov/programs/earthquake-hazards/earthquake-magnitude-energy-release-and-shaking-intensity)
- Engineering Strong Motion Database (ESM), version 3.0: [doi:10.13127/esm.3](https://doi.org/10.13127/esm.3).

## Citation

If you use SeismoGIS in your research, please cite the software and the original earthquake data providers. Suggested software citation:

> Akbar, A. Q. (2026). *SeismoGIS V1 (version 1.0.0): A QGIS plugin for earthquake catalogue retrieval, integration and geospatial visualization.* Software.

The software citation is not a substitute for the original catalogue citations or their data-use requirements.

## License and data use

The repository uses the GNU General Public License v3.0; see the repository's LICENSE file for its terms. The source databases and products remain subject to their respective terms of use; users should check those terms before redistributing data.

## Developer

**Dr. Eng. Ahmad Qasim Akbar**  
Geoscientist, Civil Engineer and Researcher  
Doctor of Engineering, Kyushu University, Japan

Research interests include engineering geology, geotechnical engineering, numerical modelling, landslide hazard assessment, machine learning and geospatial analysis.

def classFactory(iface):
    from .plugin import SeismoGIS
    return SeismoGIS(iface)

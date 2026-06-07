# et_modis.py
import ee
from datetime import datetime, timedelta

# Вызывать один раз при старте приложения (например, в server.py)
#def init_gee():
#    try:
#        ee.Initialize()
#    except Exception as e:
        # В первый раз нужно выполнить earthengine authenticate в терминале
#        raise RuntimeError(f"GEE не инициализирован: {e}")


def get_modis_et_daily(field_geometry: dict, date_start: str, date_end: str):
    """
    field_geometry: GeoJSON Polygon
    date_start, date_end: 'YYYY-MM-DD'
    Возвращает [{date: 'YYYY-MM-DD', et: float, source: 'MODIS'}, ...]
    """
    geom = ee.Geometry(field_geometry)


    # Расширение диапазона в GEE, чтобы точно захватить край запрошенного периода
    start = ee.Date(date_start)
    end   = ee.Date(date_end).advance(8, 'day')

    col = (
        ee.ImageCollection('MODIS/061/MOD16A2GF')
        .filterDate(start, end)
        .select('PET')
    )

    def scale_et(img):
        et_mm = img.multiply(0.1).rename('PET_mm')
        return et_mm.copyProperties(img, img.propertyNames())

    col_scaled = col.map(scale_et)

    def img_to_feature(img):
        dict_val = img.reduceRegion(
            reducer=ee.Reducer.mean(),
            geometry=geom,
            scale=500,
            bestEffort=True,
            maxPixels=1e13
        )
        et_val = dict_val.get('PET_mm')
        date = ee.Date(img.get('system:time_start')).format('YYYY-MM-dd')
        return ee.Feature(None, {'date': date, 'ET_8day_mm': et_val})

    series = col_scaled.map(img_to_feature)
    features = series.getInfo()['features']

    daily_et = []
    start_dt = datetime.fromisoformat(date_start)
    end_dt   = datetime.fromisoformat(date_end)

    for f in features:
        props = f['properties']
        period_start_str = props['date']
        et_8 = props['PET_8day_mm']
        if et_8 is None:
            continue
        et_daily = float(et_8) / 8.0

     #period_start_str — это дата КОНЦА 8-дневного интервала
        period_end = datetime.fromisoformat(period_start_str)
        
        # MODIS 8-дневки: считаем, что охватывают 8 суток подряд
        for i in range(8):
        # Отнимаем дни назад: от 7 до 0.
        # i=0 -> -7 дней (начало периода), i=7 -> -0 дней (конец периода)
            d = period_end - timedelta(days=7 - i)
            
            if d < start_dt or d > end_dt:
                continue
            daily_et.append({
                'date': d.strftime('%Y-%m-%d'),
                'et': round(et_daily, 3),
                'source': 'MODIS'
            })


    daily_et.sort(key=lambda x: x['date'])
    return daily_et

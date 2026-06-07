from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from sqlalchemy import text
from pydantic import BaseModel
from shapely.geometry import shape, box
from datetime import datetime, timedelta
import json
from typing import List
from aquacrop import AquaCropModel, Soil, Crop, InitialWaterContent, IrrigationManagement
import pandas as pd
import httpx

import models
import schemas
import crud
import auth
from database import engine, get_db

import ee

from et_modis import get_modis_et_daily

from typing import List, Optional

# Создаём таблицы в БД
models.Base.metadata.create_all(bind=engine)

from fastapi import UploadFile, File, Form
import zipfile
import io
import fiona
from shapely.geometry import shape as shapely_shape
from pyproj import Transformer
from shapely.ops import transform

# PostGIS
with engine.connect() as conn:
    try:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis;"))
        conn.commit()
        print("✅ PostGIS активирован")
    except Exception as e:
        print(f"⚠️ PostGIS уже установлен или ошибка: {e}")

app = FastAPI(title="Crop Yield Platform API", version="1. 0")

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ========== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ==========

def run_aquacrop_for_cell(climate_data, crop_type='Wheat', soil_type='SandyLoam', irrigation_method=0, irr_schedule_df=None):
    """
    Запускает AquaCrop для одной ячейки
    """
    daily = climate_data['daily']

    weather_df = pd.DataFrame({
        'MinTemp': daily['temperature_2m_min'],
        'MaxTemp': daily['temperature_2m_max'],
        'Precipitation': daily['precipitation_sum'],
        'ReferenceET': daily['et0_fao_evapotranspiration'],
        'Date': pd.to_datetime(daily['time'])
    })

    weather_df['MinTemp'] = weather_df['MinTemp'].astype('float64')
    weather_df['MaxTemp'] = weather_df['MaxTemp'].astype('float64')
    weather_df['Precipitation'] = weather_df['Precipitation'].astype('float64')
    weather_df['ReferenceET'] = weather_df['ReferenceET'].astype('float64')

    print("=" * 50)
    print(f"Параметры симуляции:")
    print(f"  Культура: {crop_type}")
    print(f"  Почва: {soil_type}")
    print(f"  Орошение: {irrigation_method} ({'богарное' if irrigation_method == 0 else 'с орошением'})")
    print(f"  Дней данных: {len(weather_df)}")
    print("=" * 50)
    
    sim_start_date = weather_df['Date'].min()
    sim_end_date = weather_df['Date'].max()
    
    sim_start = f"{sim_start_date.year:04d}/{sim_start_date.month:02d}/{sim_start_date.day:02d}"
    sim_end = f"{sim_end_date.year:04d}/{sim_end_date.month:02d}/{sim_end_date.day:02d}"
    planting_date_str = f"{sim_start_date.month:02d}/{sim_start_date.day:02d}"
    
    # soil = Soil(soil_type=soil_type)
    # crop = Crop(crop_type, planting_date=planting_date_str)
    # initial_water = InitialWaterContent(value=['FC'])
    
    # Почва 
    if soil_type == 'custom':
        soil = Soil('custom')
        soil.add_layer(thickness=0.1, thWP=0.156, thFC=0.341, thS=0.43,  Ksat=125, penetrability=100)
        soil.add_layer(thickness=0.2, thWP=0.167, thFC=0.311, thS=0.392, Ksat=125, penetrability=100)
        soil.add_layer(thickness=0.3, thWP=0.174, thFC=0.304, thS=0.367, Ksat=125, penetrability=100)
        soil.add_layer(thickness=0.4, thWP=0.171, thFC=0.294, thS=0.349, Ksat=125, penetrability=100)
        soil.add_layer(thickness=1.0, thWP=0.164, thFC=0.289, thS=0.339, Ksat=125, penetrability=100)

        initial_water = InitialWaterContent(
            wc_type='Prop',
            method='Layer',
            depth_layer=[1, 2, 3, 4, 5],
            value=['FC', 'FC', 'FC', 'FC', 'FC']
        )
    else:
        soil = Soil(soil_type=soil_type)
        initial_water = InitialWaterContent(value=['FC'])

    # Культура
    if crop_type == 'CustomMaize':
        crop = Crop(
            'Maize',
            planting_date=planting_date_str,
            MaxRootingCD=40,
            MaxRooting=40,
            Zmax=1
        )
    else:
        crop = Crop(crop_type, planting_date=planting_date_str)

    #irrigation = IrrigationManagement(irrigation_method=irrigation_method)
    
    #irr_schedule_df = None

    # два вида орошения: дождевое и по графику
    if irrigation_method == 3:
        if irr_schedule_df is None:
            raise HTTPException(
                status_code=400,
                detail="Для метода орошения 'по графику' (3) необходимо загрузить файл с расписанием поливов."
            )
        irrigation = IrrigationManagement(
            irrigation_method=3,
            Schedule=irr_schedule_df
        )
    else:
        irrigation = IrrigationManagement(irrigation_method=irrigation_method)
    # ------------------------------

    model = AquaCropModel(
        sim_start_time=sim_start,
        sim_end_time=sim_end,
        weather_df=weather_df,
        soil=soil,
        crop=crop,
        initial_water_content=initial_water,
        irrigation_management=irrigation
    )
    
    model.run_model(till_termination=True)
    yield_result = model._outputs.final_stats

    print("!" * 50)
    print("Результаты сбора урожая:")
    print(yield_result)
    print("!" * 50)

    if len(yield_result) > 0 and 'Yield (tonne/ha)' in yield_result.columns:
        dry_yield = yield_result['Yield (tonne/ha)'].values[0]
        fresh_yield = dry_yield * 1.15
        print(f"✅ Урожайность: сухая={dry_yield:.2f} т/га, свежая={fresh_yield:.2f} т/га")
    else:
        print("⚠️ Культура не созрела за период симуляции")
        dry_yield = 0.0
        fresh_yield = 0.0
    
    return {
        'dry_yield_t_ha': round(dry_yield, 2),
        'fresh_yield_t_ha': round(fresh_yield, 2),
        'crop': crop_type,
        'soil': soil_type,
        'irrigation': irrigation_method,
        'sim_period': f"{sim_start} to {sim_end}"
    }


def get_irrigation_label(irrigation_method: int) -> str:
    names = {
        0: "Богарное (без орошения)",
        3: "Орошение по графику"
    }
    return names.get(irrigation_method, f"Метод {irrigation_method}")

# ========== PYDANTIC MODELS ==========

class FieldData(BaseModel):
    geojson: dict


# ========== ЭНДПОИНТЫ АУТЕНТИФИКАЦИИ ==========

@app.post("/api/register", response_model=schemas.UserResponse)
def register(user: schemas.UserCreate, db: Session = Depends(get_db)):
    """Регистрация нового пользователя"""
    db_user = crud.get_user_by_username(db, username=user.username)
    if db_user:
        raise HTTPException(status_code=400, detail="Username already registered")
    
    return crud.create_user(db=db, user=user)


@app.post("/api/login", response_model=schemas.Token)
def login(form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    """Вход (получение JWT токена)"""
    user = crud.get_user_by_username(db, username=form_data.username)
    if not user or not auth.verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    access_token_expires = timedelta(minutes=auth.ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = auth.create_access_token(
        data={"sub": user.username}, expires_delta=access_token_expires
    )
    return {"access_token": access_token, "token_type": "bearer"}


@app.get("/api/me", response_model=schemas.UserResponse)
def get_current_user_info(current_user: models.User = Depends(auth.get_current_user)):
    """Получить информацию о текущем пользователе"""
    return current_user


# ========== ЭНДПОИНТЫ ДЛЯ ПОЛЕЙ ==========

@app.post("/api/fields", response_model=schemas.FieldResponse)
def create_field(
    field: schemas.FieldCreate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Создать новое поле"""
    
    # Валидация GeoJSON
    try:
        from shapely.geometry import shape
        geometry = shape(field.geojson['geometry'])
        
        # Проверка типа геометрии
        if geometry.geom_type not in ['Polygon', 'MultiPolygon']:
            raise HTTPException(
                status_code=400,
                detail=f"Неподдерживаемый тип геометрии: {geometry.geom_type}. Поддерживаются только Polygon и MultiPolygon."
            )
        
        # Проверка валидности геометрии
        if not geometry.is_valid:
            raise HTTPException(
                status_code=400,
                detail="Невалидная геометрия"
            )
        
        # Проверка площади (не больше 1000 км²)
        area_km2 = geometry.area * 12100  # примерный расчёт
        if area_km2 > 1000:
            raise HTTPException(
                status_code=400,
                detail=f"Поле слишком большое ({area_km2:.2f} км²). Максимум: 1000 км²"
            )
        
        if area_km2 < 0.0001:
            raise HTTPException(
                status_code=400,
                detail=f"Поле слишком маленькое ({area_km2:.6f} км²)"
            )
        
    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail=f"Ошибка парсинга геометрии: {str(e)}"
        )
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=f"Ошибка валидации GeoJSON: {str(e)}"
        )
    
    return crud.create_field(db=db, field=field, user_id=current_user.id)

@app.get("/api/fields")
def get_my_fields(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Получить все поля пользователя"""
    return crud.get_user_fields(db=db, user_id=current_user.id)


@app.get("/api/fields/{field_id}")
def get_field(
    field_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Получить конкретное поле"""
    field = crud.get_field_by_id(db=db, field_id=field_id, user_id=current_user.id)
    if not field:
        raise HTTPException(status_code=404, detail="Field not found")
    return field


# ========== ЭНДПОИНТЫ ДЛЯ СИМУЛЯЦИЙ ==========

@app.get("/api/fields/{field_id}/simulations")
def get_simulations(
    field_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Получить все симуляции для поля"""
    simulations = crud.get_field_simulations(db=db, field_id=field_id, user_id=current_user.id)
    if simulations is None:
        raise HTTPException(status_code=404, detail="Field not found")
    return simulations


@app.get("/api/simulations/{simulation_id}")
def get_simulation(
    simulation_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Получить детали симуляции"""
    simulation = crud.get_simulation_by_id(db=db, simulation_id=simulation_id, user_id=current_user.id)
    if not simulation:
        raise HTTPException(status_code=404, detail="Simulation not found")
    return simulation


# ========== ВСПОМОГАТЕЛЬНАЯ ФУНКЦИЯ ДЛЯ ЧТЕНИЯ TXT ==========
def read_climate_txt_to_daily_dict(file_bytes: bytes):
    import io
    import pandas as pd

    text_stream = io.StringIO(file_bytes.decode("utf-8"))
    df = pd.read_csv(text_stream, delim_whitespace=True)

    required_columns = ['Day', 'Month', 'Year', 'Tmin(C)', 'Tmax(C)', 'Prcp(mm)']
    missing = [col for col in required_columns if col not in df.columns]

    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"В климатическом файле отсутствуют столбцы: {', '.join(missing)}"
        )

    dates = pd.to_datetime(
        df[['Year', 'Month', 'Day']].rename(
            columns={'Year': 'year', 'Month': 'month', 'Day': 'day'}
        )
    )

        # определяем источник ET0
    if 'ET0(mm)' in df.columns:
        et0_series = df['ET0(mm)'].astype(float)
        et0_list = et0_series.tolist()
        et0_source = "file"
    else:
        # если колонки нет, заполняем нулями
        et0_list = [0.0] * len(df)
        et0_source = "none"

    climate_data = {
        "daily": {
            "time": dates.dt.strftime('%Y-%m-%d').tolist(),
            "temperature_2m_min": df['Tmin(C)'].astype(float).tolist(),
            "temperature_2m_max": df['Tmax(C)'].astype(float).tolist(),
            "precipitation_sum": df['Prcp(mm)'].astype(float).tolist(),
            "et0_fao_evapotranspiration": et0_list,
        },
        # дополнительно положить метаданные
        "meta": {
            "et0_source": et0_source,
            "rows": len(df)
        }

    }

    return climate_data

# ========== ОСНОВНОЙ ЭНДПОИНТ ОБРАБОТКИ ПОЛЯ ==========

@app.post("/api/process-field")
async def process_field(
    # data: dict,
    # current_user: models.User = Depends(auth.get_current_user),
    # db: Session = Depends(get_db)
    geojson: str = Form(...),
    crop_type: str = Form(...),
    soil_type: str = Form(...),
    irrigation_method: int = Form(...),
    start_date: str = Form(...),
    end_date: str = Form(...),
    field_id: int = Form(None),
    et_source: str = Form('openmeteo'),
    local_source: str = Form('openmeteo'),
    weather_file: UploadFile = File(None),
    irrigation_file: Optional[UploadFile] = File(None),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """
    Полный цикл: нарезка поля + запрос климатики + AquaCrop для всех ячеек
    """
    # старое - когда загружался именно JSON
    # geojson = data['geojson']
    # crop_type = data.get('crop_type', 'Wheat')
    # soil_type = data.get('soil_type', 'SandyLoam')
    # irrigation_method = int(data.get('irrigation_method', 0))
    # start_date = data.get('start_date', '2023-04-01')
    # end_date = data.get('end_date', '2023-10-31')
    # field_id = data.get('field_id')
    # et_source = data.get('et_source', 'openmeteo')  # источник ET ("openmeteo" / "modis")
    # weather_source = data.get('local_source', 'openmeteo')
    # custom_weather = data.get('local_weather', [])

    
    geojson = json.loads(geojson)
    weather_source = local_source
    # Валидация дат
    try:
        start_dt = datetime.strptime(start_date, '%Y-%m-%d')
        end_dt = datetime.strptime(end_date, '%Y-%m-%d')
        
        if end_dt <= start_dt:
            raise HTTPException(
                status_code=400,
                detail='Дата окончания должна быть позже даты начала'
            )
        
        period_days = (end_dt - start_dt).days
        if period_days < 30:
            raise HTTPException(
                status_code=400,
                detail='Период симуляции должен быть минимум 30 дней'
            )
        if period_days > 365:
            raise HTTPException(
                status_code=400,
                detail='Период симуляции не может превышать 365 дней'
            )
    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail=f'Неверный формат даты: {str(e)}'
        )
    
    # irrigation_names = {
    #     0: 'Богарное (без орошения)',
    #     1: 'Полное орошение',
    #     3: 'Дефицитное орошение'
    # }

    irr_schedule_df = None

    if irrigation_method == 3:
        if irrigation_file is None:
            raise HTTPException(
                status_code=400,
                detail="Для орошения по графику необходимо загрузить CSV-файл с расписанием поливов."
            )
        try:
            import io
            content = await irrigation_file.read()
            text_stream = io.StringIO(content.decode('utf-8'))
            df = pd.read_csv(text_stream)

            required_cols = ['Date', 'Depth']
            missing = [c for c in required_cols if c not in df.columns]
            if missing:
                raise HTTPException(
                    status_code=400,
                    detail=f"В файле орошения отсутствуют столбцы: {', '.join(missing)}"
                )

            # приводим типовость
            df['Date'] = pd.to_datetime(df['Date']).dt.strftime('%Y-%m-%d')
            df['Depth'] = df['Depth'].astype(float)

            irr_schedule_df = df[['Date', 'Depth']]

        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(
                status_code=400,
                detail=f"Ошибка чтения файла орошения: {str(e)}"
            )
    
    # print-диагностика
    print("=" * 50)
    print(f"Запрос на обработку поля:")
    print(f"  Пользователь: {current_user.username}")
    print(f"  Культура: {crop_type}")
    print(f"  Почва: {soil_type}")
    print(f"  Орошение: {irrigation_method}")
    print(f"  Период: {start_date} → {end_date} ({period_days} дней)")
    print(f"  Источник ET: {et_source}")
    if field_id:
        print(f"  Field ID: {field_id}")
        
    print("=" * 50)
    

    # Нарезка сетки
    field_polygon = shape(geojson['geometry'])
    minx, miny, maxx, maxy = field_polygon.bounds
    field_width = maxx - minx
    field_height = maxy - miny

    if field_width < 0.05 or field_height < 0.05:
        cell_size = max(field_width, field_height)
        cells = [{
            'center_lon': (minx + maxx) / 2,
            'center_lat': (miny + maxy) / 2,
            'coverage_percent': 100.0,
            'bounds': [minx, miny, maxx, maxy]
        }]
        note = f"Поле слишком маленькое, используется как одна ячейка"
    else:
        cell_size = 0.1
        cells = []
        
        x = minx
        while x < maxx:
            y = miny
            while y < maxy:
                cell = box(x, y, x + cell_size, y + cell_size)
                intersection = cell.intersection(field_polygon)
                
                if not intersection.is_empty and (intersection.area / cell.area) > 0.25:
                    center = cell.centroid
                    coverage = (intersection.area / cell.area) * 100
                    cells.append({
                        'center_lon': center.x,
                        'center_lat': center.y,
                        'coverage_percent': round(coverage, 2),
                        'bounds': [x, y, x + cell_size, y + cell_size]
                    })
                y += cell_size
            x += cell_size
        
        note = f"Поле нарезано на {len(cells)} ячеек"
    

    # изменение, вставляю ЕТ по MODIS
    et_modis_series = None
    if et_source == "modis":
        # GeoJSON геометрии поля
        field_geometry = geojson['geometry']
        et_modis_series = get_modis_et_daily(
            field_geometry,
            start_date,
            end_date
        )
        # Превратим список [{date, et}, ...] в словарь (дата → ET) для быстрого доступа
        et_modis_by_date = {item['date']: item['et'] for item in et_modis_series}


    # Запрос климатики и AquaCrop
    results = []
    
    custom_climate_data = None
    custom_et0_source = None

    if local_source == 'custom':  #БЛЯЯЯЯЯЯЯЯ
        if weather_file is None:
            raise HTTPException(status_code=400, detail="Не загружен климатический txt-файл")

        file_bytes = await weather_file.read()
        custom_climate_data = read_climate_txt_to_daily_dict(file_bytes)
        
        # Аккуратно читаем источник ET0
        custom_et0_source = custom_climate_data.get("meta", {}).get("et0_source", "none")


        print("=== CUSTOM WEATHER DEBUG ===")
        print("Источник климата: custom")
        print("Количество дней:", len(custom_climate_data['daily']['time']))
        print("Первые 5 дат:", custom_climate_data['daily']['time'][:5])
        print("Первые 5 Tmin:", custom_climate_data['daily']['temperature_2m_min'][:5])
        print("Первые 5 Tmax:", custom_climate_data['daily']['temperature_2m_max'][:5])
        print("Первые 5 Prcp:", custom_climate_data['daily']['precipitation_sum'][:5])
        print("============================")



    async with httpx.AsyncClient(timeout=90.0) as client:
        for idx, cell in enumerate(cells):
            try:
                # 1. Получаем климатические данные:
                # либо из Open-Meteo, либо из пользовательского txt
                if local_source == 'openmeteo':
                    url = "https://archive-api.open-meteo.com/v1/archive"
                    params = {
                        'latitude': cell['center_lat'],
                        'longitude': cell['center_lon'],
                        'start_date': start_date,
                        'end_date': end_date,
                        'daily': 'temperature_2m_max,temperature_2m_min,precipitation_sum,et0_fao_evapotranspiration'
                    }

                    response = await client.get(url, params=params)
                    response.raise_for_status()
                    climate_data = response.json()

                elif local_source == 'custom':
                    # Берём уже распарсенные данные из txt
                    climate_data = custom_climate_data

                else:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Неизвестный источник климатических данных: {local_source}"
                    )

                # 2. Обработка ET0 в зависимости от источников
                if local_source == 'custom' and custom_et0_source == 'file':
                # В txt-файле уже есть корректная ET0 --- ничего не меняем, игнорируем et_source
                    pass
                else:
                    # Либо:
                    # - local_source == 'openmeteo' (ET0 уже "пришла" с Open-Meteo),
                    # - либо local_source == 'custom', но в файле ET0 не было (custom_et0_source == 'none')
                    if local_source == 'custom' and custom_et0_source == 'file':
                        pass
                    else:
                        if et_source == "modis":
                            dates = climate_data['daily']['time']
                            et_list = []

                            for d in dates:
                                et_val = et_modis_by_date.get(d)
                                if et_val is None:
                                    et_val = 0.0
                                et_list.append(et_val)

                            climate_data['daily']['et0_fao_evapotranspiration'] = et_list

                            print("=== ET MODIS DEBUG ===")
                            print("Ячейка:", idx)
                            print("  дней в climate_data:", len(dates))
                            print("  дней в et_list:", len(et_list))
                            print("  первые 10 дат:", dates[:10])
                            print("  первые 10 ET:", et_list[:10])
                            print("  последние 10 ET:", et_list[-10:])
                            print("=======================")

                        elif et_source == "openmeteo":
                            pass

                        else:
                            raise HTTPException(
                                status_code=400,
                                detail=f"Неизвестный источник ET0: {et_source}"
                            )
                                        
                    # if et_source == "modis":
                    # # Подменяем ET0 значениями из MODIS
                    #     dates = climate_data['daily']['time']
                    #     et_list = []

                    #     for d in dates:
                    #         et_val = et_modis_by_date.get(d)
                    #         if et_val is None:
                    #             et_val = 0.0
                    #         et_list.append(et_val)

                    #     climate_data['daily']['et0_fao_evapotranspiration'] = et_list
                    # elif et_source == "openmeteo":
                    #     # Ничего не делаем:
                    #     # - при local_source == 'openmeteo' ET0 уже в climate_data
                    #     # - при local_source == 'custom' ET0 = [0.0]*N из парсера txt
                    #     pass
                    # else:
                    #     raise HTTPException(
                    #     status_code=400,
                    #     detail=f"Неизвестный источник ET0: {et_source}")

                    # # ВРЕМЕННАЯ ОТЛАДКА
                    # print("=== ET MODIS DEBUG ===")
                    # print("Ячейка:", idx)
                    # print("  дней в climate_data:", len(dates))
                    # print("  дней в et_list:", len(et_list))
                    # print("  первые 10 дат:", dates[:10])
                    # print("  первые 10 ET:", et_list[:10])
                    # print("  последние 10 ET:", et_list[-10:])
                    # print("=======================")
                
                # 3. Запускаем AquaCrop
                aquacrop_result = run_aquacrop_for_cell(
                    climate_data,
                    crop_type=crop_type,
                    soil_type=soil_type,
                    irrigation_method=irrigation_method,
                    irr_schedule_df=irr_schedule_df
                )

                results.append({
                    'cell_id': idx,
                    'location': {
                        'lon': cell['center_lon'],
                        'lat': cell['center_lat']
                    },
                    'coverage_percent': cell['coverage_percent'],
                    'bounds': cell.get('bounds'),
                    'yield': aquacrop_result,
                    'status': 'success'
                })

            except Exception as e:
                import traceback
                print("!" * 50)
                print(f"ОШИБКА при обработке ячейки {idx}:")
                print(f"Тип ошибки: {type(e).__name__}")
                print(f"Текст ошибки: {str(e)}")
                traceback.print_exc()
                print("!" * 50)

                results.append({
                    'cell_id': idx,
                    'location': {
                        'lon': cell['center_lon'],
                        'lat': cell['center_lat']
                    },
                    'coverage_percent': cell['coverage_percent'],
                    'error': str(e),
                    'status': 'failed'
                })

    # Вычисляем средние показатели
    successful = [r for r in results if r['status'] == 'success']
    if successful:
        avg_dry_yield = sum(r['yield']['dry_yield_t_ha'] for r in successful) / len(successful)
        avg_fresh_yield = sum(r['yield']['fresh_yield_t_ha'] for r in successful) / len(successful)
    else:
        avg_dry_yield = 0
        avg_fresh_yield = 0
    
    # Формируем ответ
    result_response = {
        'field_info': {
            'area_km2': round(field_polygon.area * 12100, 2),
            'note': note
        },
        'simulation': {
            'crop_type': crop_type,
            'soil_type': soil_type,
            'irrigation_method': irrigation_method,
            'period': f"{start_date} → {end_date}",
            'period_days': period_days,
            'total_cells': len(cells),
            'successful_cells': len(successful),
            'failed_cells': len(results) - len(successful),
            'irrigation_type': get_irrigation_label(irrigation_method)
        },
        'average_yield': {
            'dry_yield_t_ha': round(avg_dry_yield, 2),
            'fresh_yield_t_ha': round(avg_fresh_yield, 2)
        },
        'cells': results
    }
    
    # Сохраняем симуляцию в БД
    if field_id:
        try:
            crud.create_simulation(db=db, field_id=field_id, result_data=result_response)
            print(f"✅ Симуляция сохранена в БД для поля #{field_id}")
        except Exception as e:
            print(f"⚠️ Ошибка сохранения симуляции: {e}")
            import traceback
            traceback.print_exc()
    
    return result_response


# ========== ДОПОЛНИТЕЛЬНЫЕ ЭНДПОИНТЫ ==========

@app.post("/api/create-grid")
async def create_grid(data: FieldData):
    """
    Принимает GeoJSON поля и возвращает сетку ячеек
    """
    field_polygon = shape(data.geojson['geometry'])
    minx, miny, maxx, maxy = field_polygon.bounds
    cell_size = 0.1
    
    cells = []
    cell_id = 0
    
    x = minx
    while x < maxx:
        y = miny
        while y < maxy:
            cell = box(x, y, x + cell_size, y + cell_size)
            intersection = cell.intersection(field_polygon)
            
            if not intersection.is_empty:
                coverage = (intersection.area / cell.area) * 100
                
                if coverage > 25:
                    center = cell.centroid
                    
                    cells.append({
                        'id': cell_id,
                        'center_lon': center.x,
                        'center_lat': center.y,
                        'coverage_percent': round(coverage, 2),
                        'bounds': [x, y, x + cell_size, y + cell_size]
                    })
                    cell_id += 1
            
            y += cell_size
        x += cell_size
    
    return {
        'field_area_km2': round(field_polygon.area * 12100, 2),
        'cell_count': len(cells),
        'cell_size_degrees': cell_size,
        'cells': cells
    }


@app.post("/api/get-climate")
async def get_climate(data: dict):
    """
    Запрашивает климатические данные для одной ячейки из Open-Meteo
    """
    lat = data['lat']
    lon = data['lon']
    start_date = data.get('start_date', '2023-01-01')
    end_date = data.get('end_date', '2023-12-31')
    
    url = "https://archive-api.open-meteo.com/v1/archive"
    
    params = {
        'latitude': lat,
        'longitude': lon,
        'start_date': start_date,
        'end_date': end_date,
        'daily': 'temperature_2m_max,temperature_2m_min,precipitation_sum,et0_fao_evapotranspiration',
        'timezone': 'auto'
    }
    
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()
        climate_data = response.json()
    
    daily = climate_data['daily']
    
    return {
        'location': {'lat': lat, 'lon': lon},
        'period': {'start': start_date, 'end': end_date},
        'data_points': len(daily['time']),
        'sample_data': {
            'dates': daily['time'][:5],
            'max_temp': daily['temperature_2m_max'][:5],
            'min_temp': daily['temperature_2m_min'][:5],
            'precipitation': daily['precipitation_sum'][:5],
            'et0': daily['et0_fao_evapotranspiration'][:5]
        },
        'statistics': {
            'avg_max_temp': round(sum(daily['temperature_2m_max']) / len(daily['temperature_2m_max']), 1),
            'total_precipitation': round(sum(daily['precipitation_sum']), 1),
            'total_et0': round(sum(daily['et0_fao_evapotranspiration']), 1)
        }
    }


# ========== HEALTH CHECK ==========

@app.get("/")
def root():
    """Health check"""
    return {
        "status": "online",
        "service": "Crop Yield Platform API",
        "version": "1.0.0"
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)

#Эндпоинт удаления поля из личного кабинета
@app.delete("/api/fields/{field_id}")
def delete_field(
    field_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Удалить поле (и все его симуляции)"""
    field = db.query(models.Field).filter(
        models.Field.id == field_id,
        models.Field.owner_id == current_user.id
    ).first()
    
    if not field:
        raise HTTPException(status_code=404, detail="Field not found")
    
    db.delete(field)
    db.commit()
    
    return {"status": "success", "message": "Field deleted"}

#Эндпоинт для взятия ET из MODIS
@app.on_event("startup")
def startup_event():
    ee.Initialize(project='ee-sofiamurych') 
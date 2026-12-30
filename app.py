
import os
import time
import copy
import threading
from pathlib import Path
from datetime import datetime, timezone

import requests
from flask import Flask, render_template, request, redirect, url_for
from pymongo import MongoClient
from dotenv import load_dotenv

app = Flask(__name__)

# =====================================
# LOAD ENVIRONMENT VARIABLES
# =====================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

MONGO_URI = os.getenv("MONGO_URI")

# =====================================
# WEATHER CACHE SETTINGS
# =====================================

WEATHER_CACHE = {}
CACHE_LOCK = threading.Lock()

CACHE_DURATION = 600
STALE_CACHE_DURATION = 3600


def get_cached_weather(key):

    with CACHE_LOCK:
        item = WEATHER_CACHE.get(key)

        if item is None:
            return None, False

        saved_time, saved_weather = item
        age = time.monotonic() - saved_time

        if age <= CACHE_DURATION:
            return copy.deepcopy(saved_weather), True

        if age <= STALE_CACHE_DURATION:
            return copy.deepcopy(saved_weather), False

        return None, False


def save_cached_weather(key, weather):

    with CACHE_LOCK:
        WEATHER_CACHE[key] = (
            time.monotonic(),
            copy.deepcopy(weather)
        )


# =====================================
# MONGODB CONNECTION
# =====================================

mongo_connected = False
history_collection = None

try:

    if MONGO_URI:

        client = MongoClient(
            MONGO_URI,
            serverSelectionTimeoutMS=5000
        )

        client.admin.command("ping")

        db = client["weather_forecast_db"]
        history_collection = db["search_history"]

        mongo_connected = True

        print("MongoDB connected successfully!")

    else:

        print("MONGO_URI is missing in environment variables")

except Exception as e:

    print("MongoDB connection error:", e)


# =====================================
# WEATHER DESCRIPTION
# =====================================

def get_weather_description(code):

    descriptions = {
        0: "Clear sky",
        1: "Mainly clear",
        2: "Partly cloudy",
        3: "Overcast",
        45: "Fog",
        48: "Depositing rime fog",
        51: "Light drizzle",
        53: "Moderate drizzle",
        55: "Dense drizzle",
        56: "Freezing drizzle",
        57: "Freezing drizzle",
        61: "Slight rain",
        63: "Moderate rain",
        65: "Heavy rain",
        66: "Freezing rain",
        67: "Freezing rain",
        71: "Slight snow",
        73: "Moderate snow",
        75: "Heavy snow",
        77: "Snow grains",
        80: "Rain showers",
        81: "Moderate rain showers",
        82: "Heavy rain showers",
        85: "Snow showers",
        86: "Heavy snow showers",
        95: "Thunderstorm",
        96: "Thunderstorm with hail",
        99: "Thunderstorm with hail"
    }

    return descriptions.get(code, "Weather information")


# =====================================
# AUTOMATIC WEATHER ICON
# =====================================

def get_weather_icon(code):

    if code == 0:
        return "☀️"

    elif code == 1:
        return "🌤️"

    elif code == 2:
        return "⛅"

    elif code == 3:
        return "☁️"

    elif code in [45, 48]:
        return "🌫️"

    elif code in [51, 53, 55, 56, 57]:
        return "🌦️"

    elif code in [61, 63, 65, 66, 67, 80, 81, 82]:
        return "🌧️"

    elif code in [71, 73, 75, 77, 85, 86]:
        return "❄️"

    elif code in [95, 96, 99]:
        return "⛈️"

    return "🌡️"


# =====================================
# WEATHER BACKGROUND
# =====================================

def get_weather_background(code):

    if code in [0, 1]:
        return "sunny"

    elif code == 2:
        return "partly-cloudy"

    elif code == 3:
        return "cloudy"

    elif code in [45, 48]:
        return "foggy"

    elif code in [
        51, 53, 55, 56, 57,
        61, 63, 65, 66, 67,
        80, 81, 82
    ]:
        return "rainy"

    elif code in [71, 73, 75, 77, 85, 86]:
        return "snowy"

    elif code in [95, 96, 99]:
        return "stormy"

    return "default"


# =====================================
# INDIAN SEASON DETECTION
# =====================================

def get_indian_season():

    month = datetime.now().month

    if month in [12, 1, 2]:

        return {
            "name": "Winter",
            "icon": "❄️",
            "months": "December – February",
            "description": "Cooler mornings and evenings.",
            "background": "winter"
        }

    elif month in [3, 4, 5]:

        return {
            "name": "Summer",
            "icon": "☀️",
            "months": "March – May",
            "description": "Generally warmer and sunnier days.",
            "background": "summer"
        }

    elif month in [6, 7, 8, 9]:

        return {
            "name": "Monsoon",
            "icon": "🌧️",
            "months": "June – September",
            "description": "Rainy season with increased rainfall.",
            "background": "monsoon"
        }

    else:

        return {
            "name": "Post-Monsoon",
            "icon": "🌤️",
            "months": "October – November",
            "description": "Transition period after the monsoon.",
            "background": "post-monsoon"
        }


# =====================================
# CITY SEARCH
# =====================================

def get_city_coordinates(city):

    url = "https://geocoding-api.open-meteo.com/v1/search"

    try:

        response = requests.get(
            url,
            params={
                "name": city,
                "count": 1,
                "language": "en"
            },
            timeout=15
        )

        print("GEOCODING API STATUS:", response.status_code)

        if response.status_code == 429:

            print("GEOCODING RATE LIMIT RESPONSE:")
            print(response.text[:1000])

            raise RuntimeError(
                "The city search service is temporarily busy. "
                "Please wait and try again."
            )

        response.raise_for_status()

        data = response.json()

    except requests.exceptions.RequestException as e:

        print("GEOCODING API ERROR:", repr(e))

        raise RuntimeError(
            "Unable to connect to the city search service. "
            "Please try again later."
        ) from e

    if not data.get("results"):

        return None

    place = data["results"][0]

    return {
        "latitude": place["latitude"],
        "longitude": place["longitude"],
        "city": place["name"],
        "country": place.get("country", "")
    }


# =====================================
# CURRENT LOCATION NAME
# =====================================

def get_location_name(latitude, longitude):

    url = "https://nominatim.openstreetmap.org/reverse"

    response = requests.get(
        url,
        params={
            "lat": latitude,
            "lon": longitude,
            "format": "json"
        },
        headers={
            "User-Agent": "WeatherForecastStudentApp/1.0"
        },
        timeout=15
    )

    print("LOCATION API STATUS:", response.status_code)

    response.raise_for_status()

    data = response.json()
    address = data.get("address", {})

    city = (
        address.get("city")
        or address.get("town")
        or address.get("village")
        or address.get("suburb")
        or address.get("county")
        or "Current Location"
    )

    country = address.get("country", "")

    return city, country


# =====================================
# GET WEATHER DATA WITH CACHING
# =====================================

def get_weather(latitude, longitude):

    url = "https://api.open-meteo.com/v1/forecast"

    cache_key = (
        round(float(latitude), 3),
        round(float(longitude), 3)
    )

    cached_weather, is_fresh = get_cached_weather(cache_key)

    if is_fresh:

        print("Using fresh cached weather:", cache_key)

        return cached_weather

    params = {
        "latitude": latitude,
        "longitude": longitude,

        "current": (
            "temperature_2m,"
            "apparent_temperature,"
            "relative_humidity_2m,"
            "wind_speed_10m,"
            "weather_code"
        ),

        "hourly": (
            "temperature_2m,"
            "precipitation_probability,"
            "weather_code"
        ),

        "daily": (
            "temperature_2m_max,"
            "temperature_2m_min,"
            "precipitation_probability_max,"
            "weather_code"
        ),

        "forecast_days": 5,
        "timezone": "auto"
    }

    try:

        response = requests.get(
            url,
            params=params,
            timeout=20
        )

        print("WEATHER API STATUS:", response.status_code)

        if response.status_code == 429:

            print("WEATHER API RATE LIMIT RESPONSE:")
            print("Response body:", response.text[:1000])

            print(
                "Retry-After:",
                response.headers.get(
                    "Retry-After",
                    "Not provided"
                )
            )

            stale_weather, _ = get_cached_weather(cache_key)

            if stale_weather is not None:

                print("Using older cached weather data.")

                return stale_weather

            raise RuntimeError(
                "Open-Meteo is temporarily limiting weather requests. "
                "Please wait and try again later."
            )

        response.raise_for_status()

        data = response.json()

    except requests.exceptions.RequestException as e:

        print("WEATHER API REQUEST ERROR:", repr(e))

        stale_weather, _ = get_cached_weather(cache_key)

        if stale_weather is not None:

            print("Using cached weather after API connection error.")

            return stale_weather

        raise RuntimeError(
            "Unable to connect to the weather service. "
            "Please try again later."
        ) from e

    except RuntimeError:

        raise

    # =====================================
    # READ API DATA
    # =====================================

    current = data.get("current", {})
    hourly_data = data.get("hourly", {})
    daily_data = data.get("daily", {})

    # =====================================
    # CURRENT WEATHER
    # =====================================

    current_code = current.get("weather_code", -1)

    weather = {

        "temperature": current.get("temperature_2m", "--"),

        "feels_like": current.get(
            "apparent_temperature", "--"
        ),

        "humidity": current.get(
            "relative_humidity_2m", "--"
        ),

        "wind": current.get(
            "wind_speed_10m", "--"
        ),

        "condition": get_weather_description(current_code),

        "weather_code": current_code,

        "icon": get_weather_icon(current_code),

        "background": get_weather_background(current_code),

        "hourly": [],

        "daily": []
    }

    # =====================================
    # HOURLY FORECAST
    # =====================================

    hourly_times = hourly_data.get("time", [])

    hourly_temps = hourly_data.get(
        "temperature_2m", []
    )

    hourly_rain = hourly_data.get(
        "precipitation_probability", []
    )

    hourly_codes = hourly_data.get(
        "weather_code", []
    )

    for i in range(min(24, len(hourly_times))):

        code = (
            hourly_codes[i]
            if i < len(hourly_codes) else -1
        )

        weather["hourly"].append({

            "time": hourly_times[i],

            "temperature": (
                hourly_temps[i]
                if i < len(hourly_temps) else "--"
            ),

            "rain_probability": (
                hourly_rain[i]
                if i < len(hourly_rain) else 0
            ),

            "condition": get_weather_description(code),

            "icon": get_weather_icon(code),

            "background": get_weather_background(code)

        })

    # =====================================
    # FIVE DAY FORECAST
    # =====================================

    daily_dates = daily_data.get("time", [])

    max_temps = daily_data.get(
        "temperature_2m_max", []
    )

    min_temps = daily_data.get(
        "temperature_2m_min", []
    )

    rain_values = daily_data.get(
        "precipitation_probability_max", []
    )

    daily_codes = daily_data.get(
        "weather_code", []
    )

    for i in range(len(daily_dates)):

        code = (
            daily_codes[i]
            if i < len(daily_codes) else -1
        )

        weather["daily"].append({

            "date": daily_dates[i],

            "max_temp": (
                max_temps[i]
                if i < len(max_temps) else "--"
            ),

            "min_temp": (
                min_temps[i]
                if i < len(min_temps) else "--"
            ),

            "rain_probability": (
                rain_values[i]
                if i < len(rain_values) else 0
            ),

            "condition": get_weather_description(code),

            "icon": get_weather_icon(code),

            "background": get_weather_background(code)

        })

    # =====================================
    # SAVE SUCCESSFUL WEATHER DATA
    # =====================================

    save_cached_weather(cache_key, weather)

    print("Fresh weather data saved in cache:", cache_key)

    print(
        "DAILY FORECAST COUNT:",
        len(weather["daily"])
    )

    return weather


# =====================================
# SAVE SEARCH HISTORY
# =====================================

def save_search(city, country):

    if history_collection is None:

        return

    try:

        query_key = f"{city.lower()}_{country.lower()}"

        history_collection.update_one(
            {"query_key": query_key},

            {
                "$set": {
                    "city": city,
                    "country": country,
                    "last_searched": datetime.now(timezone.utc)
                }
            },

            upsert=True
        )

        print("Search history saved:", city)

    except Exception as e:

        print("History save error:", e)


# =====================================
# GET SEARCH HISTORY
# =====================================

def get_search_history():

    if history_collection is None:

        return []

    try:

        records = history_collection.find().sort(
            "last_searched", -1
        ).limit(10)

        return list(records)

    except Exception as e:

        print("History read error:", e)

        return []


# =====================================
# HOME ROUTE
# =====================================

@app.route("/", methods=["GET", "POST"])
def home():

    weather = None
    error = None

    place = ""
    country = ""

    try:

        if request.method == "POST":

            city = request.form.get(
                "city", ""
            ).strip()

            latitude = request.form.get(
                "latitude", ""
            ).strip()

            longitude = request.form.get(
                "longitude", ""
            ).strip()

            # CURRENT LOCATION

            if latitude and longitude:

                lat = float(latitude)
                lon = float(longitude)

                place, country = get_location_name(
                    lat, lon
                )

            # CITY SEARCH

            elif city:

                location = get_city_coordinates(city)

                if not location:

                    raise ValueError(
                        "City not found. Please try another city."
                    )

                lat = location["latitude"]
                lon = location["longitude"]

                place = location["city"]
                country = location["country"]

            else:

                raise ValueError(
                    "Please enter a city or use current location."
                )

            # GET WEATHER

            weather = get_weather(lat, lon)

            weather["city"] = place
            weather["country"] = country

            # SAVE SEARCH

            save_search(place, country)

            print(
                "DAILY FORECAST COUNT:",
                len(weather["daily"])
            )

    except Exception as e:

        error = str(e)

        print("WEATHER ERROR:", repr(e))

    season = get_indian_season()

    history = get_search_history()

    return render_template(
        "index.html",
        weather=weather,
        error=error,
        place=place,
        country=country,
        history=history,
        mongo_connected=mongo_connected,
        season=season
    )


# =====================================
# CLEAR SEARCH HISTORY
# =====================================

@app.route("/clear-history", methods=["POST"])
def clear_history():

    if history_collection is not None:

        try:

            history_collection.delete_many({})

            print("Search history cleared.")

        except Exception as e:

            print("Clear history error:", e)

    return redirect(url_for("home"))


# =====================================
# RUN APPLICATION
# =====================================

if __name__ == "__main__":

    app.run(debug=True)

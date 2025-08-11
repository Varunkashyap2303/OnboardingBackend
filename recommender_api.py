from flask import Flask, request, jsonify
from flask_cors import CORS
import psycopg2
from psycopg2.extras import RealDictCursor
import logging
import math
from typing import List, Dict, Any, Tuple, Optional
from datetime import datetime
import json

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)  # Enable CORS for frontend integration

# ---------- DATABASE CONFIG ----------
DB_CONFIG = {
    "host": "melparkingpg2025.postgres.database.azure.com",
    "dbname": "parkingdb", 
    "user": "parkingadmin",  # Update this based on your working connection test
    "password": "ParkingDB2025",
    "sslmode": "require",
    "port": 5432
}

# ---------- DISTANCE CALCULATION ----------
def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calculate the great circle distance between two points on Earth in meters.
    """
    # Convert latitude and longitude from degrees to radians
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    
    # Haversine formula
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat/2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon/2)**2
    c = 2 * math.asin(math.sqrt(a))
    
    # Radius of earth in meters
    r = 6371000
    return c * r

# ---------- DATABASE FUNCTIONS ----------
def get_db_connection():
    """Create database connection with error handling."""
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        return conn
    except Exception as e:
        logger.error(f"Database connection failed: {e}")
        raise

def fetch_available_parking_spots(user_lat: float, user_lon: float, 
                                max_distance_m: int = 1000,
                                max_results: int = 20) -> List[Dict[str, Any]]:
    """
    Fetch available parking spots within specified distance from user location.
    """
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Query for unoccupied parking spots with location data
            query = """
            SELECT 
                kerbside_id,
                zone_number,
                status_desc,
                status_norm,
                status_timestamp,
                lastupdated,
                latitude,
                longitude,
                updated_at
            FROM current_status 
            WHERE status_norm = 'UNOCCUPIED'
                AND latitude IS NOT NULL 
                AND longitude IS NOT NULL
                AND status_timestamp IS NOT NULL
            ORDER BY updated_at DESC
            LIMIT %s
            """
            
            cur.execute(query, (max_results * 3,))  # Fetch more to filter by distance
            spots = cur.fetchall()
            
            # Calculate distances and filter
            available_spots = []
            for spot in spots:
                distance = haversine_distance(
                    user_lat, user_lon, 
                    float(spot['latitude']), float(spot['longitude'])
                )
                
                if distance <= max_distance_m:
                    spot_dict = dict(spot)
                    spot_dict['distance_meters'] = round(distance, 1)
                    spot_dict['distance_formatted'] = format_distance(distance)
                    
                    # Convert timestamps to ISO format for JSON serialization
                    for field in ['status_timestamp', 'lastupdated', 'updated_at']:
                        if spot_dict[field]:
                            spot_dict[field] = spot_dict[field].isoformat()
                    
                    available_spots.append(spot_dict)
            
            # Sort by distance and limit results
            available_spots.sort(key=lambda x: x['distance_meters'])
            return available_spots[:max_results]
            
    except Exception as e:
        logger.error(f"Error fetching parking spots: {e}")
        raise
    finally:
        conn.close()

def get_parking_statistics(user_lat: float, user_lon: float, radius_m: int = 500) -> Dict[str, Any]:
    """
    Get parking statistics for the area around user location.
    """
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Get counts by status within approximate radius
            # Using a simple bounding box for performance (can be refined with PostGIS)
            lat_offset = radius_m / 111320  # Approximate meters to degrees
            lon_offset = radius_m / (111320 * math.cos(math.radians(user_lat)))
            
            query = """
            SELECT 
                status_norm,
                COUNT(*) as count
            FROM current_status
            WHERE latitude BETWEEN %s AND %s
                AND longitude BETWEEN %s AND %s
                AND latitude IS NOT NULL
                AND longitude IS NOT NULL
            GROUP BY status_norm
            """
            
            cur.execute(query, (
                user_lat - lat_offset, user_lat + lat_offset,
                user_lon - lon_offset, user_lon + lon_offset
            ))
            
            results = cur.fetchall()
            stats = {row['status_norm']: row['count'] for row in results}
            
            total = sum(stats.values())
            return {
                'total_spots': total,
                'unoccupied': stats.get('UNOCCUPIED', 0),
                'occupied': stats.get('OCCUPIED', 0),
                'unknown': stats.get('UNKNOWN', 0),
                'availability_rate': round(stats.get('UNOCCUPIED', 0) / max(total, 1) * 100, 1),
                'search_radius_meters': radius_m
            }
            
    except Exception as e:
        logger.error(f"Error fetching parking statistics: {e}")
        raise
    finally:
        conn.close()

# ---------- UTILITY FUNCTIONS ----------
def format_distance(distance_m: float) -> str:
    """Format distance in a human-readable way."""
    if distance_m < 1000:
        return f"{int(distance_m)}m"
    else:
        return f"{distance_m/1000:.1f}km"

def validate_coordinates(lat: float, lon: float) -> bool:
    """Validate that coordinates are reasonable for Melbourne area."""
    # Melbourne approximate bounds
    if not (-38.5 <= lat <= -37.5 and 144.5 <= lon <= 145.5):
        return False
    return True

# ---------- API ENDPOINTS ----------
@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint."""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.utcnow().isoformat(),
        'service': 'parking-recommendation-api'
    })

@app.route('/api/parking/recommend', methods=['POST'])
def recommend_parking():
    """
    Main endpoint for parking recommendations.
    
    Expected JSON payload:
    {
        "latitude": -37.8136,
        "longitude": 144.9631,
        "max_distance": 1000,  // optional, default 1000m
        "max_results": 10      // optional, default 20
    }
    """
    try:
        # Parse request data
        data = request.get_json()
        if not data:
            return jsonify({'error': 'JSON payload required'}), 400
        
        # Extract coordinates
        try:
            user_lat = float(data.get('latitude'))
            user_lon = float(data.get('longitude'))
        except (TypeError, ValueError):
            return jsonify({'error': 'Invalid latitude or longitude'}), 400
        
        # Validate coordinates
        if not validate_coordinates(user_lat, user_lon):
            return jsonify({'error': 'Coordinates outside Melbourne area'}), 400
        
        # Optional parameters
        max_distance = int(data.get('max_distance', 1000))
        max_results = int(data.get('max_results', 20))
        
        # Validate limits
        if max_distance > 5000:  # 5km max
            max_distance = 5000
        if max_results > 50:  # 50 results max
            max_results = 50
        
        # Fetch parking spots
        spots = fetch_available_parking_spots(
            user_lat, user_lon, max_distance, max_results
        )
        
        # Get area statistics
        stats = get_parking_statistics(user_lat, user_lon, 500)
        
        # Build response
        response = {
            'status': 'success',
            'timestamp': datetime.utcnow().isoformat(),
            'user_location': {
                'latitude': user_lat,
                'longitude': user_lon
            },
            'search_parameters': {
                'max_distance_meters': max_distance,
                'max_results': max_results
            },
            'area_statistics': stats,
            'recommendations': spots,
            'count': len(spots)
        }
        
        return jsonify(response)
        
    except Exception as e:
        logger.error(f"Error in recommend_parking: {e}")
        return jsonify({
            'status': 'error',
            'error': 'Internal server error',
            'timestamp': datetime.utcnow().isoformat()
        }), 500

@app.route('/api/parking/stats', methods=['POST'])
def get_area_stats():
    """
    Get parking statistics for a specific area.
    
    Expected JSON payload:
    {
        "latitude": -37.8136,
        "longitude": 144.9631,
        "radius": 500  // optional, default 500m
    }
    """
    try:
        data = request.get_json()
        if not data:
            return jsonify({'error': 'JSON payload required'}), 400
        
        user_lat = float(data.get('latitude'))
        user_lon = float(data.get('longitude'))
        radius = int(data.get('radius', 500))
        
        if not validate_coordinates(user_lat, user_lon):
            return jsonify({'error': 'Coordinates outside Melbourne area'}), 400
        
        stats = get_parking_statistics(user_lat, user_lon, radius)
        
        return jsonify({
            'status': 'success',
            'timestamp': datetime.utcnow().isoformat(),
            'location': {
                'latitude': user_lat,
                'longitude': user_lon
            },
            'statistics': stats
        })
        
    except Exception as e:
        logger.error(f"Error in get_area_stats: {e}")
        return jsonify({
            'status': 'error',
            'error': 'Internal server error',
            'timestamp': datetime.utcnow().isoformat()
        }), 500

# ---------- ERROR HANDLERS ----------
@app.errorhandler(404)
def not_found(error):
    return jsonify({
        'status': 'error',
        'error': 'Endpoint not found',
        'available_endpoints': [
            'POST /api/parking/recommend',
            'POST /api/parking/stats',
            'GET /health'
        ]
    }), 404

@app.errorhandler(500)
def internal_error(error):
    return jsonify({
        'status': 'error', 
        'error': 'Internal server error',
        'timestamp': datetime.utcnow().isoformat()
    }), 500

# ---------- MAIN ----------
if __name__ == '__main__':
    # Test database connection on startup
    try:
        test_conn = get_db_connection()
        test_conn.close()
        logger.info("Database connection successful")
    except Exception as e:
        logger.error(f"Database connection failed on startup: {e}")
        exit(1)
    
    # Run the app
    app.run(
        host='0.0.0.0',
        port=5000,
        debug=True  # Set to False in production
    )
import requests
import json
from datetime import datetime

# API Configuration
API_BASE_URL = "http://localhost:5000"

def test_health_check():
    """Test the health check endpoint."""
    print("Testing health check...")
    try:
        response = requests.get(f"{API_BASE_URL}/health")
        print(f"Status: {response.status_code}")
        print(f"Response: {json.dumps(response.json(), indent=2)}")
        return response.status_code == 200
    except Exception as e:
        print(f"Health check failed: {e}")
        return False

def test_parking_recommendations():
    """Test parking recommendations endpoint."""
    print("\nTesting parking recommendations...")
    
    # Melbourne CBD coordinates (near Flinders Street Station)
    test_payload = {
        "latitude": -37.8183,
        "longitude": 144.9671,
        "max_distance": 500,  # 500 meters
        "max_results": 10
    }
    
    try:
        response = requests.post(
            f"{API_BASE_URL}/api/parking/recommend",
            json=test_payload,
            headers={'Content-Type': 'application/json'}
        )
        
        print(f"Status: {response.status_code}")
        
        if response.status_code == 200:
            data = response.json()
            print(f"Found {data['count']} available spots")
            print(f"Area stats: {data['area_statistics']}")
            
            # Show first few recommendations
            if data['recommendations']:
                print("\nTop recommendations:")
                for i, spot in enumerate(data['recommendations'][:3], 1):
                    print(f"  {i}. Spot {spot['kerbside_id']}")
                    print(f"     Distance: {spot['distance_formatted']}")
                    print(f"     Zone: {spot['zone_number']}")
                    print(f"     Status: {spot['status_desc']}")
                    print(f"     Last updated: {spot['updated_at']}")
                    print()
            else:
                print("No available spots found in the area.")
                
        else:
            print(f"Error: {response.text}")
            
    except Exception as e:
        print(f"Request failed: {e}")

def test_area_stats():
    """Test area statistics endpoint."""
    print("\nTesting area statistics...")
    
    test_payload = {
        "latitude": -37.8136,
        "longitude": 144.9631,
        "radius": 1000  # 1km radius
    }
    
    try:
        response = requests.post(
            f"{API_BASE_URL}/api/parking/stats",
            json=test_payload,
            headers={'Content-Type': 'application/json'}
        )
        
        print(f"Status: {response.status_code}")
        
        if response.status_code == 200:
            data = response.json()
            stats = data['statistics']
            print(f"Area statistics within {stats['search_radius_meters']}m:")
            print(f"  Total spots: {stats['total_spots']}")
            print(f"  Available: {stats['unoccupied']}")
            print(f"  Occupied: {stats['occupied']}")
            print(f"  Unknown: {stats['unknown']}")
            print(f"  Availability rate: {stats['availability_rate']}%")
        else:
            print(f"Error: {response.text}")
            
    except Exception as e:
        print(f"Request failed: {e}")

def test_invalid_requests():
    """Test error handling with invalid requests."""
    print("\nTesting error handling...")
    
    # Test invalid coordinates
    invalid_payload = {
        "latitude": 0,  # Invalid for Melbourne
        "longitude": 0,
        "max_distance": 500
    }
    
    try:
        response = requests.post(
            f"{API_BASE_URL}/api/parking/recommend",
            json=invalid_payload,
            headers={'Content-Type': 'application/json'}
        )
        print(f"Invalid coordinates - Status: {response.status_code}")
        if response.status_code != 200:
            print(f"  Expected error: {response.json()['error']}")
    except Exception as e:
        print(f"Request failed: {e}")
    
    # Test missing data
    try:
        response = requests.post(
            f"{API_BASE_URL}/api/parking/recommend",
            json={},  # Empty payload
            headers={'Content-Type': 'application/json'}
        )
        print(f"Empty payload - Status: {response.status_code}")
        if response.status_code != 200:
            print(f"  Expected error: {response.json()['error']}")
    except Exception as e:
        print(f"Request failed: {e}")

if __name__ == "__main__":
    print("Testing Parking Recommendation API")
    print("=" * 50)
    
    # Run all tests
    if test_health_check():
        test_parking_recommendations()
        test_area_stats() 
        test_invalid_requests()
    else:
        print("API is not running. Please start the Flask server first.")
        print("Run: python parking_api.py")
    
    print("\nTesting complete!")
    
    # Example curl commands
    print("\nExample curl commands:")
    print("Health check:")
    print(f"curl -X GET {API_BASE_URL}/health")
    print()
    print("Get recommendations:")
    print(f"""curl -X POST {API_BASE_URL}/api/parking/recommend \\
  -H "Content-Type: application/json" \\
  -d '{{"latitude": -37.8183, "longitude": 144.9671, "max_distance": 500}}'""")
    print()
    print("Get area stats:")
    print(f"""curl -X POST {API_BASE_URL}/api/parking/stats \\
  -H "Content-Type: application/json" \\
  -d '{{"latitude": -37.8136, "longitude": 144.9631, "radius": 1000}}'""")
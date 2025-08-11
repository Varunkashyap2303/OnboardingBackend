import requests
import json
from pprint import pprint

def test_melbourne_api():
    """Test the Melbourne parking API directly to understand its structure."""
    
    api_url = "https://data.melbourne.vic.gov.au/api/explore/v2.1/catalog/datasets/on-street-parking-bay-sensors/records"
    
    print("Testing Melbourne Parking API")
    print("=" * 50)
    
    # Test different parameter combinations
    test_configs = [
        {"limit": 5},
        {"limit": 10, "offset": 0},
        {"limit": 5, "select": "*"},
    ]
    
    for i, params in enumerate(test_configs, 1):
        print(f"\n--- Test {i}: {params} ---")
        
        try:
            response = requests.get(api_url, params=params, timeout=30)
            print(f"Status Code: {response.status_code}")
            print(f"Content-Type: {response.headers.get('content-type')}")
            
            if response.status_code == 200:
                try:
                    data = response.json()
                    print(f"Response type: {type(data)}")
                    
                    if isinstance(data, dict):
                        print(f"Top-level keys: {list(data.keys())}")
                        
                        # Check for results
                        if 'results' in data:
                            results = data['results']
                            print(f"Results count: {len(results)}")
                            
                            if results and len(results) > 0:
                                print("\nFirst result structure:")
                                first_result = results[0]
                                
                                # Save the first complete record for detailed analysis
                                with open("melbourne_first_record.json", "w") as f:
                                    json.dump(first_result, f, indent=2, default=str)
                                
                                print("Structure of first result:")
                                pprint(first_result, depth=3, width=100)
                                
                                # Look for the actual sensor data
                                if isinstance(first_result, dict):
                                    # Common patterns for the actual data
                                    data_locations = [
                                        first_result,  # Root level
                                        first_result.get('record', {}),  # In 'record' field
                                        first_result.get('fields', {}),  # In 'fields' field
                                        first_result.get('properties', {}),  # In 'properties' field
                                    ]
                                    
                                    for location_name, data_location in [
                                        ("root", data_locations[0]),
                                        ("record", data_locations[1]), 
                                        ("fields", data_locations[2]),
                                        ("properties", data_locations[3])
                                    ]:
                                        if isinstance(data_location, dict) and data_location:
                                            print(f"\nData in '{location_name}':")
                                            for key, value in data_location.items():
                                                print(f"  {key}: {value} ({type(value).__name__})")
                        
                        # Check total count
                        if 'total_count' in data:
                            print(f"\nTotal available records: {data['total_count']}")
                        if 'nhits' in data:
                            print(f"Total hits: {data['nhits']}")
                        
                        print(f"\nSaved first record to 'melbourne_first_record.json'")
                        
                        # Success - we got good data, no need to try other configs
                        return data
                        
                except json.JSONDecodeError as e:
                    print(f"JSON parsing failed: {e}")
                    print(f"Raw response (first 500 chars): {response.text[:500]}")
            else:
                print(f"HTTP Error: {response.status_code}")
                print(f"Response: {response.text[:200]}")
                
        except requests.exceptions.RequestException as e:
            print(f"Request failed: {e}")
    
    return None

def analyze_parking_fields(data):
    """Analyze the parking data to find relevant fields."""
    print("\nPARKING FIELD ANALYSIS")
    print("=" * 30)
    
    if not data or not isinstance(data, dict) or 'results' not in data:
        print("No valid data to analyze")
        return
    
    results = data['results']
    if not results:
        print("No results to analyze")
        return
    
    # Analyze first few records to find field patterns
    field_analysis = {}
    
    for i, record in enumerate(results[:5]):
        print(f"\n--- Record {i+1} ---")
        
        # Find the actual data within the record
        data_sources = []
        if isinstance(record, dict):
            data_sources.append(("root", record))
            if 'record' in record:
                data_sources.append(("record", record['record']))
            if 'fields' in record:
                data_sources.append(("fields", record['fields']))
        
        for source_name, source_data in data_sources:
            if isinstance(source_data, dict):
                print(f"  {source_name} fields:")
                for key, value in source_data.items():
                    print(f"    {key}: {str(value)[:50]}{'...' if len(str(value)) > 50 else ''}")
                    
                    # Track field patterns
                    if key not in field_analysis:
                        field_analysis[key] = {'count': 0, 'sample_values': []}
                    field_analysis[key]['count'] += 1
                    if len(field_analysis[key]['sample_values']) < 3:
                        field_analysis[key]['sample_values'].append(str(value))
    
    print(f"\nFIELD SUMMARY across {len(results)} records:")
    print("-" * 40)
    for field, info in sorted(field_analysis.items()):
        print(f"{field}: appears {info['count']} times")
        print(f"  Sample values: {info['sample_values']}")

def check_real_time_data():
    """Check if the API returns real-time data with recent timestamps."""
    print("\nCHECKING DATA FRESHNESS")
    print("=" * 30)
    
    api_url = "https://data.melbourne.vic.gov.au/api/explore/v2.1/catalog/datasets/on-street-parking-bay-sensors/records"
    
    try:
        # Get more records to check timestamps
        response = requests.get(api_url, params={"limit": 20}, timeout=30)
        
        if response.status_code == 200:
            data = response.json()
            
            if 'results' in data and data['results']:
                from datetime import datetime, timezone
                
                timestamps_found = []
                
                for record in data['results'][:10]:  # Check first 10
                    # Look for timestamp fields in various locations
                    data_sources = [record]
                    if isinstance(record, dict):
                        if 'record' in record:
                            data_sources.append(record['record'])
                        if 'fields' in record:
                            data_sources.append(record['fields'])
                    
                    for source in data_sources:
                        if isinstance(source, dict):
                            for key, value in source.items():
                                key_lower = key.lower()
                                if any(word in key_lower for word in ['time', 'date', 'updated', 'timestamp']):
                                    timestamps_found.append((key, value))
                
                if timestamps_found:
                    print("Timestamp fields found:")
                    for field, value in timestamps_found[:10]:  # Show first 10
                        print(f"  {field}: {value}")
                    
                    # Check how recent the data is
                    now = datetime.now(timezone.utc)
                    print(f"\nCurrent time: {now}")
                    print("This will help determine if data is real-time")
                else:
                    print("No timestamp fields found")
            
        else:
            print(f"Failed to fetch data: {response.status_code}")
            
    except Exception as e:
        print(f"Error checking timestamps: {e}")

if __name__ == "__main__":
    # Test the API
    data = test_melbourne_api()
    
    if data:
        # Analyze the parking fields
        analyze_parking_fields(data)
        
        # Check data freshness
        check_real_time_data()
        
        print("\nAPI analysis complete!")
        print("\nKey files created:")
        print("  - melbourne_first_record.json (detailed record structure)")
        print("\nNext steps:")
        print("1. Review the field analysis above")
        print("2. Check melbourne_first_record.json for complete structure")  
        print("3. Update your ingestion script based on actual field names")
        
    else:
        print("\nCould not retrieve data from Melbourne API")
        print("Possible issues:")
        print("- API endpoint changed")
        print("- Network connectivity issues") 
        print("- API requires authentication")
        print("- Rate limiting in effect")
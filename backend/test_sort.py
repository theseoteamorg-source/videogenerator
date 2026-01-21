from backend.utils import natural_sort_key

def test_natural_sort():
    test_cases = [
        "Video 10",
        "video 2",
        "Video 1",
        "video 02",
        "Video 11"
    ]
    
    expected = [
        "Video 1",
        "video 02",
        "video 2",
        "Video 10",
        "Video 11"
    ]
    
    sorted_cases = sorted(test_cases, key=natural_sort_key)
    print(f"Original: {test_cases}")
    print(f"Sorted:   {sorted_cases}")
    
    # Simple check for the main ones
    assert sorted_cases.index("video 2") < sorted_cases.index("Video 10")
    assert sorted_cases.index("Video 1") < sorted_cases.index("video 2")
    print("Test passed!")

if __name__ == "__main__":
    test_natural_sort()

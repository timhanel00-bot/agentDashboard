def test_settings_api_stores_the_key_in_terok(client, terok, api_key):
    endpoint = "/api/runtimes/claude-api/settings"
    assert client.get(endpoint).json() == {"key_set": False}
    assert client.put(endpoint, json={"api_key": "x"}).status_code == 400
    response = client.put(endpoint, json={"api_key": api_key})
    assert response.status_code == 200
    assert response.json() == {"key_set": True}
    assert api_key not in response.text
    assert client.get(endpoint).json() == {"key_set": True}
    assert client.put(endpoint, json={"api_key": ""}).json() == {"key_set": False}

# OptionsExpiryDetail


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**underlying_symbol** | **str** |  | 
**system_asset_index** | **int** |  | 
**expiry_ts** | **int** |  | 
**status** | **str** |  | 
**settlement_status** | **str** |  | 
**twap_window_start** | **int** |  | 
**forward_price** | **str** |  | 
**forward_price_timestamp** | **int** |  | 
**settlement_estimate** | **str** |  | 
**twap_covered_ms** | **int** |  | 
**settlement_price** | **str** |  | 
**order_books** | [**List[OptionsOrderBookEntry]**](OptionsOrderBookEntry.md) |  | 

## Example

```python
from lighter.models.options_expiry_detail import OptionsExpiryDetail

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsExpiryDetail from a JSON string
options_expiry_detail_instance = OptionsExpiryDetail.from_json(json)
# print the JSON string representation of the object
print(OptionsExpiryDetail.to_json())

# convert the object into a dict
options_expiry_detail_dict = options_expiry_detail_instance.to_dict()
# create an instance of OptionsExpiryDetail from a dict
options_expiry_detail_from_dict = OptionsExpiryDetail.from_dict(options_expiry_detail_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



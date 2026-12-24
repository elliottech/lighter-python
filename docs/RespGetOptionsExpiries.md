# RespGetOptionsExpiries


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**code** | **int** |  | 
**message** | **str** |  | [optional] 
**expiries** | [**List[OptionsExpiryDetail]**](OptionsExpiryDetail.md) |  | 
**next_cursor** | **str** |  | [optional] 

## Example

```python
from lighter.models.resp_get_options_expiries import RespGetOptionsExpiries

# TODO update the JSON string below
json = "{}"
# create an instance of RespGetOptionsExpiries from a JSON string
resp_get_options_expiries_instance = RespGetOptionsExpiries.from_json(json)
# print the JSON string representation of the object
print(RespGetOptionsExpiries.to_json())

# convert the object into a dict
resp_get_options_expiries_dict = resp_get_options_expiries_instance.to_dict()
# create an instance of RespGetOptionsExpiries from a dict
resp_get_options_expiries_from_dict = RespGetOptionsExpiries.from_dict(resp_get_options_expiries_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



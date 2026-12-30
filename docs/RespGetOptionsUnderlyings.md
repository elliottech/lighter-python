# RespGetOptionsUnderlyings


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**code** | **int** |  | 
**message** | **str** |  | [optional] 
**underlyings** | [**List[OptionsUnderlying]**](OptionsUnderlying.md) |  | 

## Example

```python
from lighter.models.resp_get_options_underlyings import RespGetOptionsUnderlyings

# TODO update the JSON string below
json = "{}"
# create an instance of RespGetOptionsUnderlyings from a JSON string
resp_get_options_underlyings_instance = RespGetOptionsUnderlyings.from_json(json)
# print the JSON string representation of the object
print(RespGetOptionsUnderlyings.to_json())

# convert the object into a dict
resp_get_options_underlyings_dict = resp_get_options_underlyings_instance.to_dict()
# create an instance of RespGetOptionsUnderlyings from a dict
resp_get_options_underlyings_from_dict = RespGetOptionsUnderlyings.from_dict(resp_get_options_underlyings_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



# RespGetOptionsRfqs


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**code** | **int** |  | 
**message** | **str** |  | [optional] 
**rfqs** | [**List[OptionsRfq]**](OptionsRfq.md) |  | 
**next_cursor** | **str** |  | 

## Example

```python
from lighter.models.resp_get_options_rfqs import RespGetOptionsRfqs

# TODO update the JSON string below
json = "{}"
# create an instance of RespGetOptionsRfqs from a JSON string
resp_get_options_rfqs_instance = RespGetOptionsRfqs.from_json(json)
# print the JSON string representation of the object
print(RespGetOptionsRfqs.to_json())

# convert the object into a dict
resp_get_options_rfqs_dict = resp_get_options_rfqs_instance.to_dict()
# create an instance of RespGetOptionsRfqs from a dict
resp_get_options_rfqs_from_dict = RespGetOptionsRfqs.from_dict(resp_get_options_rfqs_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



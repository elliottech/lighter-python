# RespGetOptionsRfq


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**code** | **int** |  | 
**message** | **str** |  | [optional] 
**rfq** | [**OptionsRfq**](OptionsRfq.md) |  | [optional] 

## Example

```python
from lighter.models.resp_get_options_rfq import RespGetOptionsRfq

# TODO update the JSON string below
json = "{}"
# create an instance of RespGetOptionsRfq from a JSON string
resp_get_options_rfq_instance = RespGetOptionsRfq.from_json(json)
# print the JSON string representation of the object
print(RespGetOptionsRfq.to_json())

# convert the object into a dict
resp_get_options_rfq_dict = resp_get_options_rfq_instance.to_dict()
# create an instance of RespGetOptionsRfq from a dict
resp_get_options_rfq_from_dict = RespGetOptionsRfq.from_dict(resp_get_options_rfq_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



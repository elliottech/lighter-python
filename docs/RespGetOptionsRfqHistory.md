# RespGetOptionsRfqHistory


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**code** | **int** |  | 
**message** | **str** |  | [optional] 
**entries** | [**List[OptionsRfqHistoryEntry]**](OptionsRfqHistoryEntry.md) |  | 
**next_cursor** | **str** |  | 

## Example

```python
from lighter.models.resp_get_options_rfq_history import RespGetOptionsRfqHistory

# TODO update the JSON string below
json = "{}"
# create an instance of RespGetOptionsRfqHistory from a JSON string
resp_get_options_rfq_history_instance = RespGetOptionsRfqHistory.from_json(json)
# print the JSON string representation of the object
print(RespGetOptionsRfqHistory.to_json())

# convert the object into a dict
resp_get_options_rfq_history_dict = resp_get_options_rfq_history_instance.to_dict()
# create an instance of RespGetOptionsRfqHistory from a dict
resp_get_options_rfq_history_from_dict = RespGetOptionsRfqHistory.from_dict(resp_get_options_rfq_history_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



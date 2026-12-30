# OptionsRfqHistoryEntry


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**tx_hash** | **str** |  | 
**type** | **str** |  | 
**rfq_index** | **int** |  | 
**transaction_time** | **int** |  | 
**block_height** | **int** |  | 
**status** | **str** |  | 
**error** | [**OptionsRfqReason**](OptionsRfqReason.md) |  | [optional] 
**system_asset_index** | **int** |  | [optional] 
**symbol** | **str** |  | 
**legs** | [**List[OptionsRfqLeg]**](OptionsRfqLeg.md) |  | 
**cleared_rfq_index** | **int** |  | [optional] 
**execution** | [**OptionsRfqExecution**](OptionsRfqExecution.md) |  | [optional] 
**client_rfq_index** | **int** |  | [optional] 

## Example

```python
from lighter.models.options_rfq_history_entry import OptionsRfqHistoryEntry

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsRfqHistoryEntry from a JSON string
options_rfq_history_entry_instance = OptionsRfqHistoryEntry.from_json(json)
# print the JSON string representation of the object
print(OptionsRfqHistoryEntry.to_json())

# convert the object into a dict
options_rfq_history_entry_dict = options_rfq_history_entry_instance.to_dict()
# create an instance of OptionsRfqHistoryEntry from a dict
options_rfq_history_entry_from_dict = OptionsRfqHistoryEntry.from_dict(options_rfq_history_entry_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



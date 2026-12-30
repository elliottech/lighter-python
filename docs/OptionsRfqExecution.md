# OptionsRfqExecution


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**tx_hash** | **str** |  | 
**rfq_index** | **int** |  | 
**role** | **str** |  | 
**is_ask** | **bool** |  | [optional] 
**side** | **str** |  | [optional] 
**result** | **str** |  | 
**reason** | [**OptionsRfqReason**](OptionsRfqReason.md) |  | [optional] 
**raw_quote_amount** | **int** |  | 
**quote_amount** | **str** |  | 
**quote_account_index** | **int** |  | [optional] 
**legs** | [**List[OptionsRfqLeg]**](OptionsRfqLeg.md) |  | 
**transaction_time** | **int** |  | 
**client_rfq_index** | **int** |  | [optional] 

## Example

```python
from lighter.models.options_rfq_execution import OptionsRfqExecution

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsRfqExecution from a JSON string
options_rfq_execution_instance = OptionsRfqExecution.from_json(json)
# print the JSON string representation of the object
print(OptionsRfqExecution.to_json())

# convert the object into a dict
options_rfq_execution_dict = options_rfq_execution_instance.to_dict()
# create an instance of OptionsRfqExecution from a dict
options_rfq_execution_from_dict = OptionsRfqExecution.from_dict(options_rfq_execution_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



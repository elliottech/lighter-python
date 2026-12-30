# OptionsRfq


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**rfq_index** | **int** |  | 
**system_asset_index** | **int** |  | 
**symbol** | **str** |  | 
**account_index** | **int** |  | [optional] 
**recipient_account_index** | **int** |  | [optional] 
**is_own** | **bool** |  | 
**expired_at** | **int** |  | 
**legs** | [**List[OptionsRfqLeg]**](OptionsRfqLeg.md) |  | 
**bids** | [**List[OptionsRfqQuote]**](OptionsRfqQuote.md) |  | 
**asks** | [**List[OptionsRfqQuote]**](OptionsRfqQuote.md) |  | 
**client_rfq_index** | **int** |  | [optional] 

## Example

```python
from lighter.models.options_rfq import OptionsRfq

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsRfq from a JSON string
options_rfq_instance = OptionsRfq.from_json(json)
# print the JSON string representation of the object
print(OptionsRfq.to_json())

# convert the object into a dict
options_rfq_dict = options_rfq_instance.to_dict()
# create an instance of OptionsRfq from a dict
options_rfq_from_dict = OptionsRfq.from_dict(options_rfq_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



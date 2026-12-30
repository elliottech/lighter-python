# OptionsRfqQuote


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**raw_amount** | **int** |  | 
**amount** | **str** |  | 
**expired_at** | **int** |  | 
**account_index** | **int** |  | [optional] 
**is_own** | **bool** |  | 

## Example

```python
from lighter.models.options_rfq_quote import OptionsRfqQuote

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsRfqQuote from a JSON string
options_rfq_quote_instance = OptionsRfqQuote.from_json(json)
# print the JSON string representation of the object
print(OptionsRfqQuote.to_json())

# convert the object into a dict
options_rfq_quote_dict = options_rfq_quote_instance.to_dict()
# create an instance of OptionsRfqQuote from a dict
options_rfq_quote_from_dict = OptionsRfqQuote.from_dict(options_rfq_quote_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



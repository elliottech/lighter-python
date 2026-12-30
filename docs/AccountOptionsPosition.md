# AccountOptionsPosition


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**market_id** | **int** |  | 
**option_type** | **str** |  | 
**strike** | **str** |  | 
**end_timestamp** | **int** |  expiry | 
**sign** | **int** |  | 
**size** | **str** |  contracts, magnitude only; combine with sign | 
**entry_quote** | **str** |  premium paid (long) or received (short) for the open size | 
**avg_entry_price** | **str** |  premium per contract | 
**underlying_symbol** | **str** |  | 
**expiry_ts** | **int** |  | 
**mark_price** | **str** |  null until the market has an oracle mark | 
**position_value** | **str** |  signed USDC at the oracle mark (intrinsic on the forward without one); payoff once settled | 
**unrealized_pnl** | **str** |  position_value - sign * entry_quote | 
**delta** | **str** |  position greeks: instrument greeks x signed contracts; null when the instrument has none (see options market stats) or once settled | 
**gamma** | **str** |  | 
**theta** | **str** |  | 
**vega** | **str** |  | 

## Example

```python
from lighter.models.account_options_position import AccountOptionsPosition

# TODO update the JSON string below
json = "{}"
# create an instance of AccountOptionsPosition from a JSON string
account_options_position_instance = AccountOptionsPosition.from_json(json)
# print the JSON string representation of the object
print(AccountOptionsPosition.to_json())

# convert the object into a dict
account_options_position_dict = account_options_position_instance.to_dict()
# create an instance of AccountOptionsPosition from a dict
account_options_position_from_dict = AccountOptionsPosition.from_dict(account_options_position_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



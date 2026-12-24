# OptionsMargin


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**margin_mode** | **str** |  SM: standard margin; PM: portfolio margin (account_trading_mode 2), whose legs are margined with their system asset in portfolio_risk, so initial_margin and maintenance_margin are 0 | 
**options_value** | **str** |  signed USDC at the oracle mark, the sum of the legs&#39; position_value, as portfolio_value and total_asset_value count it; for margin math use engine_value | 
**engine_value** | **str** |  signed USDC at the risk engine&#39;s value (each leg at max(mark, intrinsic on the forward)), as the committer counts it; use it for margin and liquidation math (cross account value, margin ratio, margin usage warnings), as available_balance, margin_usage, leverage, cross_asset_value and liquidation prices do; portfolio margin: the legs at the mark, settled expiries at their exercise value | [optional] 
**initial_margin** | **str** |  includes the value of long legs | 
**maintenance_margin** | **str** |  | 
**options_margin_unavailable** | **bool** |  standard margin only: true when the server could not compute the options requirement; then engine_value, initial_margin and maintenance_margin are empty, available_balance is 0, margin_warning is none, the margin fields are empty and liquidation prices are 0, never values without the options | [optional] 

## Example

```python
from lighter.models.options_margin import OptionsMargin

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsMargin from a JSON string
options_margin_instance = OptionsMargin.from_json(json)
# print the JSON string representation of the object
print(OptionsMargin.to_json())

# convert the object into a dict
options_margin_dict = options_margin_instance.to_dict()
# create an instance of OptionsMargin from a dict
options_margin_from_dict = OptionsMargin.from_dict(options_margin_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



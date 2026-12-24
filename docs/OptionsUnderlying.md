# OptionsUnderlying


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**system_asset_index** | **int** |  | 
**symbol** | **str** |  | 
**asset_id** | **int** |  the underlying&#39;s spot asset (its index source); null when none | 
**status** | **str** |  | 
**index_price** | **str** |  null until the underlying has an index price | 
**index_price_timestamp** | **int** |  ms, 0 when never set | 
**index_price_24h_change** | **float** |  percent; null without a 24h reference | 
**perp_market_id** | **int** |  linked perp for hedges, null when none | 
**settlement_asset** | **str** |  | 
**tick_size** | **str** |  order price tick in USDC of the underlying&#39;s books; each book carries its own on optionsExpiries; empty until the options oracle publishes it | [optional] 
**tick_size_steps** | [**List[OptionsTickSizeStep]**](OptionsTickSizeStep.md) |  the ticks replacing tick_size above each price, ascending; empty when the tick is flat | [optional] 
**risk_params** | [**OptionsRiskParams**](OptionsRiskParams.md) |  | 
**mmp_delta_decimals** | **int** |  the decimals of the market maker protection quantity and delta limits: setMMP takes them as integers scaled by 10^mmp_delta_decimals | [optional] 
**mmp_vega_decimals** | **int** |  the decimals of the market maker protection vega limits: setMMP takes them as integers scaled by 10^mmp_vega_decimals | [optional] 

## Example

```python
from lighter.models.options_underlying import OptionsUnderlying

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsUnderlying from a JSON string
options_underlying_instance = OptionsUnderlying.from_json(json)
# print the JSON string representation of the object
print(OptionsUnderlying.to_json())

# convert the object into a dict
options_underlying_dict = options_underlying_instance.to_dict()
# create an instance of OptionsUnderlying from a dict
options_underlying_from_dict = OptionsUnderlying.from_dict(options_underlying_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



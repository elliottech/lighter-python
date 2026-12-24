# RespGetTradingModePreview


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**code** | **int** |  | 
**message** | **str** |  | [optional] 
**account_index** | **int** |  | 
**account_trading_mode** | **int** |  | [optional] 
**target_mode** | **int** |  | 
**total_account_value** | **str** |  in the target mode, as the engine computes it | 
**initial_margin_req** | **str** |  in the target mode | 
**maintenance_margin_req** | **str** |  in the target mode | 
**order_margin** | **str** |  margin the resting orders reserve in the target mode | 
**available_balance** | **str** |  total_account_value - initial_margin_req - order_margin, never below 0 | 
**meets_initial_margin** | **bool** |  total_account_value &gt;&#x3D; initial_margin_req in the target mode: a what-if for the account as it is now, positions and orders included, held in the target mode; it does not say the switch is allowed (see blockers), so it can be true while blockers is not empty | 
**blockers** | **List[str]** |  what the engine&#39;s switch checks reject today, on the account in its current mode; empty when the switch would go through. Gate the switch on this, not on meets_initial_margin. Standard &lt;-&gt; portfolio margin switches only flat: open_positions for any perps or options position; margin_requirement only when switching to portfolio margin, for a non-zero standard margin requirement now (any position, or a non-USDC margin balance), the same check the engine runs | 

## Example

```python
from lighter.models.resp_get_trading_mode_preview import RespGetTradingModePreview

# TODO update the JSON string below
json = "{}"
# create an instance of RespGetTradingModePreview from a JSON string
resp_get_trading_mode_preview_instance = RespGetTradingModePreview.from_json(json)
# print the JSON string representation of the object
print(RespGetTradingModePreview.to_json())

# convert the object into a dict
resp_get_trading_mode_preview_dict = resp_get_trading_mode_preview_instance.to_dict()
# create an instance of RespGetTradingModePreview from a dict
resp_get_trading_mode_preview_from_dict = RespGetTradingModePreview.from_dict(resp_get_trading_mode_preview_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



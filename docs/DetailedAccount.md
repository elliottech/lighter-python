# DetailedAccount


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**code** | **int** |  | 
**message** | **str** |  | [optional] 
**account_type** | **int** |  | 
**account_trading_mode** | **int** | Classic&#x3D;0, Unified&#x3D;1, and PortfolioMargin&#x3D;2 | [optional] 
**index** | **int** |  | 
**l1_address** | **str** |  | 
**cancel_all_time** | **int** |  | 
**total_order_count** | **int** |  | 
**total_isolated_order_count** | **int** |  | 
**pending_order_count** | **int** |  | 
**available_balance** | **str** |  | 
**status** | **int** |  | 
**collateral** | **str** |  | 
**account_index** | **int** |  | 
**name** | **str** |  | 
**description** | **str** |  | 
**can_invite** | **bool** |  Remove After FE uses L1 meta endpoint | 
**referral_points_percentage** | **str** |  Remove After FE uses L1 meta endpoint | 
**positions** | [**List[AccountPosition]**](AccountPosition.md) |  | 
**assets** | [**List[AccountAsset]**](AccountAsset.md) |  | 
**total_asset_value** | **str** |  options legs at the oracle mark | 
**cross_asset_value** | **str** |  liquidation input: options legs at the risk engine&#39;s value (mark floored at intrinsic on the forward); for portfolio margin accounts the portfolio liquidation value (options at the mark, margin assets at their liquidation threshold) | 
**pool_info** | [**PublicPoolInfo**](PublicPoolInfo.md) |  | [optional] 
**shares** | [**List[PublicPoolShare]**](PublicPoolShare.md) |  | [optional] 
**created_at** | **int** |  | 
**transaction_time** | **int** |  | 
**pending_unlocks** | [**List[PendingUnlock]**](PendingUnlock.md) |  | [optional] 
**approved_integrators** | [**List[ApprovedIntegrator]**](ApprovedIntegrator.md) |  | [optional] 
**can_rfq** | **bool** |  | 
**cross_initial_margin_requirement** | **str** |  | 
**cross_maintenance_margin_requirement** | **str** |  | 
**can_rfq_market_ids** | **List[str]** |  | 
**metadata** | [**SubAccountMetadata**](SubAccountMetadata.md) |  | 
**agent_enabled** | **bool** |  | 
**bo_positions** | [**List[AccountBinaryOptionsPosition]**](AccountBinaryOptionsPosition.md) |  | [optional] 
**maintenance_margin_ratio** | **str** |  cross_maintenance_margin_requirement / cross_asset_value; cross maintenance margin requirement / cross account value, both as liquidation uses them (options legs at the risk engine&#39;s value, see options_margin.engine_value; for portfolio margin accounts the portfolio maintenance margin over the portfolio liquidation value); liquidation at 1; 0 without a requirement; 100 (the cap) when the account value is at or below 0 | [optional] 
**margin_warning** | **str** |  from maintenance_margin_ratio: warning at 0.80 or more, critical at 0.95 or more (Liquidations Doc); computed on account updates, so it can lag mark moves between updates | [optional] 
**options_margin** | [**OptionsMargin**](OptionsMargin.md) |  | [optional] 
**options_positions** | [**List[AccountOptionsPosition]**](AccountOptionsPosition.md) |  | [optional] 
**portfolio_risk** | [**PortfolioRisk**](PortfolioRisk.md) |  | [optional] 
**portfolio_risk_unavailable** | **bool** |  portfolio margin accounts only: true when the server could not compute the portfolio risk; then available_balance is 0, margin_warning is none, and the margin fields (cross_initial_margin_requirement, cross_maintenance_margin_requirement, cross_asset_value, maintenance_margin_ratio, options_margin engine_value, initial_margin and maintenance_margin) are empty, never standard margin values; portfolio_risk is left out | [optional] 
**available_order_balance** | **str** |  the cross free margin for new options orders and for orders in other markets, as the engine checks it | [optional] 

## Example

```python
from lighter.models.detailed_account import DetailedAccount

# TODO update the JSON string below
json = "{}"
# create an instance of DetailedAccount from a JSON string
detailed_account_instance = DetailedAccount.from_json(json)
# print the JSON string representation of the object
print(DetailedAccount.to_json())

# convert the object into a dict
detailed_account_dict = detailed_account_instance.to_dict()
# create an instance of DetailedAccount from a dict
detailed_account_from_dict = DetailedAccount.from_dict(detailed_account_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



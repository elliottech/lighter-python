# PortfolioAssetRisk


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**system_asset_index** | **int** |  | 
**symbol** | **str** |  | 
**worst_loss** | **str** |  | 
**maintenance_worst_loss** | **str** |  | 
**delta_floor** | **str** |  | 
**large_delta_charge** | **str** |  | 
**short_option_charge** | **str** |  | 
**funding_provision** | **str** |  | 
**initial_margin_req** | **str** |  | 
**maintenance_margin_req** | **str** |  | 

## Example

```python
from lighter.models.portfolio_asset_risk import PortfolioAssetRisk

# TODO update the JSON string below
json = "{}"
# create an instance of PortfolioAssetRisk from a JSON string
portfolio_asset_risk_instance = PortfolioAssetRisk.from_json(json)
# print the JSON string representation of the object
print(PortfolioAssetRisk.to_json())

# convert the object into a dict
portfolio_asset_risk_dict = portfolio_asset_risk_instance.to_dict()
# create an instance of PortfolioAssetRisk from a dict
portfolio_asset_risk_from_dict = PortfolioAssetRisk.from_dict(portfolio_asset_risk_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



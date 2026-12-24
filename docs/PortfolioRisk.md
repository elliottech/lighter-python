# PortfolioRisk


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**total_account_value** | **str** |  | 
**initial_margin_req** | **str** |  | 
**maintenance_margin_req** | **str** |  | 
**order_margin** | **str** |  | 
**available_balance** | **str** |  | 
**assets** | [**List[PortfolioAssetRisk]**](PortfolioAssetRisk.md) |  | 

## Example

```python
from lighter.models.portfolio_risk import PortfolioRisk

# TODO update the JSON string below
json = "{}"
# create an instance of PortfolioRisk from a JSON string
portfolio_risk_instance = PortfolioRisk.from_json(json)
# print the JSON string representation of the object
print(PortfolioRisk.to_json())

# convert the object into a dict
portfolio_risk_dict = portfolio_risk_instance.to_dict()
# create an instance of PortfolioRisk from a dict
portfolio_risk_from_dict = PortfolioRisk.from_dict(portfolio_risk_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



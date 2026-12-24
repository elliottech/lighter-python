# PerpsOrderBookDetail


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**symbol** | **str** |  | 
**market_id** | **int** |  | 
**market_type** | **str** |  | 
**base_asset_id** | **int** |  options: the underlying asset | 
**quote_asset_id** | **int** |  | 
**status** | **str** |  | 
**taker_fee** | **str** |  | 
**maker_fee** | **str** |  | 
**liquidation_fee** | **str** |  | 
**min_base_amount** | **str** |  | 
**min_quote_amount** | **str** |  | 
**supported_size_decimals** | **int** |  | 
**supported_price_decimals** | **int** |  | 
**supported_quote_decimals** | **int** |  | 
**order_quote_limit** | **str** |  | 
**size_decimals** | **int** |  | 
**price_decimals** | **int** |  | 
**quote_multiplier** | **int** |  | 
**default_initial_margin_fraction** | **int** |  | 
**min_initial_margin_fraction** | **int** |  | 
**maintenance_margin_fraction** | **int** |  | 
**closeout_margin_fraction** | **int** |  | 
**last_trade_price** | **float** |  | 
**daily_trades_count** | **int** |  | 
**daily_base_token_volume** | **float** |  | 
**daily_quote_token_volume** | **float** |  | 
**daily_price_low** | **float** |  | 
**daily_price_high** | **float** |  | 
**daily_price_change** | **float** |  | 
**open_interest** | **float** |  | 
**daily_chart** | **Dict[str, float]** |  | 
**market_config** | [**MarketConfig**](MarketConfig.md) |  | 
**strategy_index** | **int** |  | 
**is_maker_fee_enabled** | **bool** |  | 
**is_taker_fee_enabled** | **bool** |  | 
**funding_clamp_small** | **str** |  | 
**funding_clamp_big** | **str** |  | 
**base_interest_rate** | **str** |  | 
**created_at** | **str** |  | 
**mark_price** | **str** |  | 
**index_price** | **str** |  | 
**multiplier** | **str** |  | 
**market_flags** | **int** |  | 
**funding_premium_multiplier** | **int** |  | 
**start_timestamp** | **int** |  | 
**end_timestamp** | **int** |  | 
**settlement_type** | **int** |  | 
**settlement_price** | **int** |  | 
**settlement_cap** | **int** |  | 
**outcome** | **int** |  | 
**default_price** | **int** |  | 
**operator_account_index** | **int** |  | 
**is_frozen** | **bool** |  | 
**option_type** | **str** |  options only, absent for other markets | [optional] 
**options_expiry_index** | **int** |  options only, OptionsExpiry slot; absent for other markets and for slot 0 | [optional] 
**strike** | **str** |  options only, in price units, absent for other markets | [optional] 

## Example

```python
from lighter.models.perps_order_book_detail import PerpsOrderBookDetail

# TODO update the JSON string below
json = "{}"
# create an instance of PerpsOrderBookDetail from a JSON string
perps_order_book_detail_instance = PerpsOrderBookDetail.from_json(json)
# print the JSON string representation of the object
print(PerpsOrderBookDetail.to_json())

# convert the object into a dict
perps_order_book_detail_dict = perps_order_book_detail_instance.to_dict()
# create an instance of PerpsOrderBookDetail from a dict
perps_order_book_detail_from_dict = PerpsOrderBookDetail.from_dict(perps_order_book_detail_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



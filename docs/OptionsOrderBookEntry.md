# OptionsOrderBookEntry


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**symbol** | **str** |  | 
**market_id** | **int** |  | 
**market_slot_id** | **int** |  internal only: the reusable tree slot backing this market; never serialized, users only know market_id (the public market index) | [optional] 
**market_type** | **str** |  | 
**base_asset_id** | **int** |  options: the underlying asset | 
**quote_asset_id** | **int** |  | 
**status** | **str** |  waiting-for-settlement and settled are binary options only | 
**taker_fee** | **str** |  | 
**is_taker_fee_enabled** | **bool** |  | 
**maker_fee** | **str** |  | 
**is_maker_fee_enabled** | **bool** |  | 
**liquidation_fee** | **str** |  | 
**min_base_amount** | **str** |  | 
**min_quote_amount** | **str** |  | 
**order_quote_limit** | **str** |  | 
**supported_size_decimals** | **int** |  | 
**supported_price_decimals** | **int** |  | 
**supported_quote_decimals** | **int** |  | 
**created_at** | **str** |  | 
**multiplier** | **str** |  | 
**start_timestamp** | **int** |  | 
**end_timestamp** | **int** |  | 
**open_interest** | **str** |  | 
**open_interest_limit** | **str** |  perps: both sides, in base tokens; binary options and options: contracts, the unit of open_interest; options markets created by the operator use (1&lt;&lt;48)-1 size ticks (281474976710655, the largest the tx encodes): no per-market limit; the global types.MaxOpenInterest is (1&lt;&lt;56)-1 size ticks, larger, so it does not bind first | [optional] 
**open_interest_usd** | **str** |  perps only: both sides, in USDC at the mark price | [optional] 
**outcome** | **int** |  | 
**operator_account_index** | **int** |  | 
**fee_collector_account_index** | **int** |  | 
**settlement_cap** | **int** |  | 
**settlement_type** | **int** |  | 
**settlement_price** | **int** |  | 
**default_price** | **int** |  | 
**option_type** | **str** |  options only, absent for other markets | 
**strike** | **str** |  options only, in price units, absent for other markets | 
**options_expiry_index** | **int** |  options only, OptionsExpiry slot; absent for other markets and for slot 0 | [optional] 
**mark_price** | **str** |  options only, oracle mark in price units; absent for other markets and without a mark | [optional] 
**is_frozen** | **bool** |  | 
**market_deployer** | **str** |  | 
**size_decimals** | **int** |  | 
**price_decimals** | **int** |  | 
**expiry_ts** | **int** |  | 
**underlying_symbol** | **str** |  | 
**tick_size** | **str** |  order price tick of the book in USDC, checked on order entry against the limit price; empty until the options oracle publishes it | [optional] 
**tick_size_steps** | [**List[OptionsTickSizeStep]**](OptionsTickSizeStep.md) |  the ticks replacing tick_size above each price, ascending; empty when the tick is flat | [optional] 
**stats** | [**OptionsMarketStats**](OptionsMarketStats.md) |  | 

## Example

```python
from lighter.models.options_order_book_entry import OptionsOrderBookEntry

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsOrderBookEntry from a JSON string
options_order_book_entry_instance = OptionsOrderBookEntry.from_json(json)
# print the JSON string representation of the object
print(OptionsOrderBookEntry.to_json())

# convert the object into a dict
options_order_book_entry_dict = options_order_book_entry_instance.to_dict()
# create an instance of OptionsOrderBookEntry from a dict
options_order_book_entry_from_dict = OptionsOrderBookEntry.from_dict(options_order_book_entry_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)



# Data dictionary: e-commerce sample database

## Business definitions
Revenue is the sum of quantity * unit_price * (1 - discount) over order_items, counting only orders whose status is 'completed'. Cancelled and refunded orders never count toward revenue. Net sales, sales and turnover all mean revenue.

## Time periods
Dates are stored as ISO text (YYYY-MM-DD) in orders.order_date and customers.signup_date. Use strftime('%Y-%m', order_date) for months. Quarters: Q1 is January to March, Q2 is April to June, Q3 is July to September, Q4 is October to December. In SQLite compute a quarter with (CAST(strftime('%m', order_date) AS INTEGER) + 2) / 3. All order data covers calendar year 2025.

## Order metrics
Average order value (AOV) is revenue divided by the number of distinct completed orders. Order count means COUNT(DISTINCT orders.id) over completed orders. Units sold is SUM(order_items.quantity) over completed orders.

## Table customers
One row per customer. Columns: id, name, email, region (North, South, East or West), segment (Consumer, SMB or Enterprise), signup_date. Email is personal data and must never be shown in reports.

## Table products
One row per product. Columns: id, name, category (Hardware, Software, Services or Accessories), unit_price (list price in USD).

## Table orders
One row per order. Columns: id, customer_id (references customers.id), order_date, status (completed, cancelled or refunded).

## Table order_items
One row per product line inside an order. Columns: id, order_id (references orders.id), product_id (references products.id), quantity, discount (fraction between 0 and 0.15, for example 0.10 means ten percent off).

## Joins
To attribute revenue to a region join order_items to orders on order_items.order_id = orders.id, then orders to customers on orders.customer_id = customers.id. To attribute revenue to a category join order_items to products on order_items.product_id = products.id.

## Active customers
An active customer is a customer with at least one completed order in the period being analysed.

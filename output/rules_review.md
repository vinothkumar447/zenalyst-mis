# Compiled rules: what to check

Compiled by: **offline reader** · rules hash `af78083f3b5ae057`

## Ambiguous or conflicting rules (flagged, not guessed)

- none found

## Rules the spec language could not express

- none

## Category rules, in the order they are tried

- `5a-revenue` → **Revenue**: `{"all": [{"field": "source", "op": "eq", "value": "sap"}, {"field": "doc_type", "op": "eq", "value": "Sales"}]}`
- `5a-collections` → **Collections**: `{"all": [{"field": "source", "op": "in", "value": ["tally", "bank"]}, {"field": "party_kind", "op": "eq", "value": "customer"}]}`
- `5b-vendor-category` → **{party_category}**: `{"field": "party_kind", "op": "eq", "value": "vendor"}`
- `5d-bank-charges` → **Bank charges**: `{"field": "text", "op": "regex", "value": "chgs|charges|chrg"}`
- `5c-payroll` → **Payroll**: `{"field": "text", "op": "contains_any", "value": ["salary", "salaries", "sal upload", "payroll"]}`
- `5c-statutory` → **Statutory**: `{"field": "text", "op": "regex", "value": "\\bgst\\b|\\btds\\b|\\bpf\\b|\\besi\\b|epfo|cbdt|tax pmt|gstr"}`
- `5c-rent` → **Rent**: `{"field": "text", "op": "contains_any", "value": ["rent"]}`
- `5c-finance-cost` → **Finance cost**: `{"field": "text", "op": "contains_any", "value": ["loan", "emi"]}`
- `5d-interest-income` → **Interest income**: `{"all": [{"field": "direction", "op": "eq", "value": "in"}, {"field": "text", "op": "regex", "value": "interest|\\bint\\b"}]}`

## Flags

- `7-high-value` → **high_value**: `{"field": "amount", "op": "gte", "value": 1000000.0}`
- `7-no-reference` → **no_reference**: `{"all": [{"any": [{"field": "voucher_type", "op": "in", "value": ["Receipt", "Payment"]}, {"field": "source", "op": "eq", "value": "bank"}]}, {"field": "party_id", "op": "not_blank"}, {"field": "reference", "op": "blank"}]}`
- `7-cheque` → **cheque**: `{"any": [{"all": [{"field": "source", "op": "eq", "value": "bank"}, {"field": "is_cheque", "op": "eq", "value": true}]}, {"all": [{"field": "source", "op": "eq", "value": "tally"}, {"field": "cheque_number", "op": "not_blank"}]}]}`

## How each party was categorised

| ID | Name | Category | Decided by |
|---|---|---|---|
| V20104 | Sri Balaji Cements Pvt Ltd | Materials | keyword 'cement' |
| V20107 | Vijayanagar Steel Traders | Materials | keyword 'steel' |
| V20111 | Sri Lakshmi Sand & Aggregates | Materials | keyword 'aggregate' |
| V20115 | Kaveri Ready Mix Concrete Pvt Ltd | Materials | keyword 'ready-mix concrete' |
| V20118 | Mysore Bricks & Blocks | Materials | keyword 'block' |
| V20122 | Annapurna Hardware Stores | Materials | keyword 'hardware' |
| V20125 | Surya Electricals & Cables | Materials | keyword 'electricals' |
| V20129 | Ganesh Plumbing Supplies | Materials | keyword 'plumbing' |
| V20133 | Deccan Paints & Coatings | Materials | keyword 'paint' |
| V20136 | Bharat Tiles & Sanitaryware | Materials | keyword 'sanitary' |
| V20140 | Hosur Glass & Aluminium Works | Materials | keyword 'glass' |
| V20143 | Prakash Timber Depot | Materials | keyword 'timber' |
| V20147 | Navaratna Steel Rolling Mills Pvt Ltd | Materials | keyword 'steel' |
| V20150 | Om Sai Waterproofing Solutions | Materials | keyword 'waterproofing' |
| V20154 | Sri Venkateswara Granites | Materials | keyword 'granite' |
| V20211 | Ravi Kumar Labour Contractor | Subcontract | keyword 'contractor' |
| V20214 | Manjunath Shuttering Works | Subcontract | keyword 'shuttering' |
| V20218 | Sri Durga Electrical Contractors | Subcontract | keyword 'electrical contractor' |
| V20221 | Patil Bar Bending Works | Subcontract | keyword 'bar bending' |
| V20225 | Coastal Fabrication & Welding | Subcontract | keyword 'fabrication' |
| V20228 | Basavanna Painting Contractors | Subcontract | keyword 'painting contractor' |
| V20232 | Sai Krupa Earthworks | Subcontract | keyword 'earthworks' |
| V20311 | Hampi Earthmovers & Equipment Hire | Equipment hire | keyword 'equipment hire' |
| V20314 | Shree Cranes & Hoists | Equipment hire | keyword 'crane' |
| V20318 | Tumkur Transit Mixers | Equipment hire | keyword 'transit mixer' |
| V20321 | Raghavendra Scaffolding Rentals | Equipment hire | keyword 'scaffolding' |
| V20411 | Mehta & Rao Structural Consultants | Professional fees | keyword 'consultant' |
| V20414 | Iyer Architects LLP | Professional fees | keyword 'architect' |
| V20418 | Precision Land Surveyors | Professional fees | keyword 'surveyor' |
| V20421 | SafeSite Security Services | Professional fees | keyword 'security service' |
| V20425 | GreenLeaf Testing Laboratories | Professional fees | keyword 'testing lab' |
| V20511 | Nandi Roadlines | Logistics | keyword 'roadlines' |
| V20514 | Shakti Diesel Suppliers | Logistics | keyword 'diesel' |

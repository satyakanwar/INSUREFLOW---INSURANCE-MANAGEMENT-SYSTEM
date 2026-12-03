# Staff guide: products, payments and policies
audience: staff
url: /products

## Creating a plan
Open Products and choose New plan (products:write). Enter code, name, category, plan type, entry ages, maximum members, sum insured options (Rs 50,000 to Rs 5,00,00,000), coverage, exclusions, waiting periods and key features. A new plan starts inactive.

## Rating tables
A plan cannot be activated without a rating table. Rating tables are versioned: publishing a new version deactivates the previous one, and each quote records the version it used. Age bands must be contiguous and cover the plan's member-age range; floater plans need member factors for 1 up to the maximum members.

## Tax settings
Tax is a dated setting under Tax settings (staff only). The rate in force on the quote date applies. Verify current tax rules before relying on the seeded demo values.

## Payments and refunds
Open Payments to view payments (payments:read). The payable amount always comes from the policy service, never from the customer. Manual refunds need payments:refund and can never exceed the amount paid minus earlier refunds. Failed policy creation after a payment triggers an automatic refund.

## Policy cancellations
Customers request cancellation; staff with policies:manage decide it. Refund rules: not yet started gives a full refund; within the 30-day free-look period, premium minus a charge; later, pro-rata for unexpired days if no claim was approved this term; otherwise no refund.

## Renewals
Renewal opens 30 days before expiry with a 30-day grace period after it. Reminders go out automatically 30, 15 and 7 days before expiry.

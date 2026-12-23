# Agency memory proposal for Arnab

This is a design for a later release. Company memory stays inside a single workspace today.

## Who can opt in

Limit sharing to two active client workspaces of the same agency. Check the
parent relationship and consent on every read. An agency admin cannot opt
a client in. The destination owner creates a short-lived invitation, the
source owner selects named companies and approved fields, and the recipient
owner accepts that exact selection and expiry. No unrelated or onward sharing.

## What can cross

Start with a small list of company attributes the client owns and has
permission to distribute. Record provenance for each field. Exclude contact
data, notes, corrections, credentials, free-form answers, customer-specific
criteria, source quotes and questions. A derived answer inherits the most
restrictive license among its inputs. Changing a label or correcting a value
does not remove restrictions.

Block paid-provider material until the relevant order form and any required
written permission explicitly cover delivery to another client.

- [Apollo’s terms, section 3](https://www.apollo.io/terms) restrict third-party distribution of its database and services. A right to use data internally does not establish a right to distribute it across clients.
- [Hunter’s content policy](https://hunter.io/transparency/content-policy/) requires prior written authorization for third-party sharing or resale of Hunter data.
- For [People Data Labs](https://privacy.peopledatalabs.com/policies?name=services-subscription-agreement), check the signed subscription agreement and any redistribution addendum. No cross-client license has been verified here.
- For other providers, search results and website text, require a documented grant for the specific use. Unknown rights keep the field private.

## Keeping questions private

Publish only approved values into a separate, revocable grant. A client
reads the allowed fields by company and public field identifier. Never
search another client's memory by question, expose question hashes or return
information about cache hits, prompts, models or costs. A missing field and
a denied field give the same response. Never send the recipient's query back
to the source. Keep shared values out of local memory, model examples,
exports, webhooks and downstream automations until revocation can be enforced
there too.

## Withdrawal and verification

Either owner can revoke. Expiry, a change in parent, loss of a license or
deletion of the source observation also closes access. Clear the payload and
invalidate cached results immediately. Retain an audit record of consent,
access and withdrawal without storing client questions. Tell both clients
that revocation cannot recall copies already viewed or saved.

Before launch, test two consenting clients, an unrelated client, a revoked
grant and an expired license. Verify that requests for withheld fields cannot
reveal whether another client researched them.

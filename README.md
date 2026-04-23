# AWS Provider Attribute Introduction Finder

This project contains a small Python script that finds the first `hashicorp/aws` provider version where a specific resource attribute appears in the provider documentation.
It can also report the first version where the resource itself appears.

By default the script uses unauthenticated GitHub API requests. This is usually enough, but if you need more than 60 requests per hour you can pass a GitHub token explicitly with `-t/--token`. For public repositories, the minimum required permission is `public_repo`; the broader `repo` permission includes it.

The script uses GitHub as the source of truth:

- it lists provider versions from the repository tags
- it fetches the raw documentation file for the resource in each tag
- it finds the first provider version where the resource exists
- it checks whether the attribute is already present in that first resource version
- it uses binary search only when the attribute was introduced after the resource itself

## Why GitHub

Terraform Registry pages are rendered through a JavaScript application, so the initial HTML is not a reliable source for this kind of automation. The provider repository tags and raw documentation files are much easier to query and validate.

## Requirements

- Python 3.10+
- network access to:
  - `api.github.com`
  - `raw.githubusercontent.com`

No external Python packages are required.

## Usage

```bash
python3 aws_provider_info.py --resource aws_db_instance --attribute manage_master_user_password
```

Short flags are also supported:

```bash
python3 aws_provider_info.py -r aws_db_instance -a manage_master_user_password
```

If you only provide the resource, the script returns the first version where the resource documentation exists:

```bash
python3 aws_provider_info.py -r aws_db_instance
```

If you want authenticated GitHub API requests, pass a token explicitly:

```bash
python3 aws_provider_info.py -r aws_db_instance -a manage_master_user_password -t "$GH_TOKEN"
```

Example output:

```text
Attribute 'manage_master_user_password' for resource 'aws_db_instance' introduced in version 4.61.0
```

```text
Resource 'aws_db_instance' introduced in version 3.0.0
```

## Documentation paths checked

The script currently checks these paths in each tagged version:

- `website/docs/r/<resource>.html.markdown`
- `docs/resources/<resource>.md`

This covers the common documentation layouts used by the provider repository.

Pass the resource name in its Terraform form, for example `aws_db_instance`.

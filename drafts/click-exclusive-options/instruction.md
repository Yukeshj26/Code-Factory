# Add mutually exclusive option groups to `click.Option`

The repository in `/app` is the `click` command-line library. Command-line tools
often need options that cannot be combined, such as `--json` and `--yaml`.
Today every such tool has to check for the conflict by hand inside its callback.

Add built-in support for **mutually exclusive option groups**.

## Interface

`click.Option` (and therefore `@click.option(...)`) accepts a new keyword
argument:

```python
exclusive_group: str | None = None
```

* The value is stored on the option as the attribute `exclusive_group`
  (`None` when not given).
* Any value other than `None` or a non-empty `str` (for example `""`, `5`, a
  list or `bytes`) raises `TypeError` when the option is created.

## Behaviour

Within a single invocation of a single command:

1. If two or more options of that command that share the same non-`None`
   `exclusive_group` are each **supplied on the command line**, parameter
   processing fails with a `click.UsageError`. In a standalone run this shows
   the usual usage line followed by an `Error:` line, and the exit code is `2`.
   The command callback must not run.
2. An option counts as supplied on the command line only if its value came from
   the command line (`ParameterSource.COMMANDLINE`). Values that come from an
   environment variable, a declared default, `default_map` or a prompt never
   count.
3. Giving the *same* option more than once is not a conflict.
4. Options with no group never conflict with anything. Options in *different*
   groups never conflict with each other.
5. Groups are scoped to one command. Options of a parent group command and
   options of one of its subcommands never conflict, even if they use the same
   group name.
6. When `Context.resilient_parsing` is true (for example during shell
   completion) no conflict error is raised and the values are parsed as usual.

## Error message

The message of the `UsageError` is exactly:

```
Options '<first>' and '<second>' are mutually exclusive.
```

* `<first>` and `<second>` are the first two conflicting options **in
  declaration order**, i.e. their order in `Command.params`. With decorators
  this is the order they are written from top to bottom. It does not depend on
  the order on the command line.
* Each name is the option's first declared name, written exactly as in its
  declaration: `--color` for `"--color/--no-color"`, `-f` for `("-f", "--file")`,
  `--file` for `("--file", "-f")`.

## Constraints

* Do not change the output of `Option.to_info_dict()` or of `--help`.
* Do not change the behaviour of options that do not use `exclusive_group`.
* The existing test-suite must keep passing.

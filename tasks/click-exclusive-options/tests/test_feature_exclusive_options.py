"""Feature tests: mutually exclusive option groups (``exclusive_group``)."""

import click
import pytest
from click.testing import CliRunner


def make_cli(**callback_flags):
    calls = []

    @click.command()
    @click.option("--json", "use_json", is_flag=True, exclusive_group="format")
    @click.option("--yaml", "use_yaml", is_flag=True, exclusive_group="format")
    @click.option("--csv", "use_csv", is_flag=True, exclusive_group="format")
    @click.option("--verbose", "-v", is_flag=True)
    def cli(use_json, use_yaml, use_csv, verbose):
        calls.append((use_json, use_yaml, use_csv, verbose))
        click.echo("ok")

    cli.calls = calls
    return cli


def test_attribute_is_exposed():
    opt = click.Option(["--a"], exclusive_group="g")
    assert opt.exclusive_group == "g"
    assert click.Option(["--b"]).exclusive_group is None


def test_conflict_is_usage_error_with_exit_code_2():
    cli = make_cli()
    result = CliRunner().invoke(cli, ["--json", "--yaml"])
    assert result.exit_code == 2
    assert "Options '--json' and '--yaml' are mutually exclusive." in result.output
    assert "Usage:" in result.output


def test_error_names_follow_declaration_order_not_command_line_order():
    cli = make_cli()
    result = CliRunner().invoke(cli, ["--yaml", "--json"])
    assert result.exit_code == 2
    assert "Options '--json' and '--yaml' are mutually exclusive." in result.output


def test_three_conflicting_options_name_first_two_declared():
    cli = make_cli()
    result = CliRunner().invoke(cli, ["--csv", "--yaml", "--json"])
    assert result.exit_code == 2
    assert "Options '--json' and '--yaml' are mutually exclusive." in result.output


def test_callback_not_invoked_on_conflict():
    cli = make_cli()
    CliRunner().invoke(cli, ["--json", "--csv"])
    assert cli.calls == []


def test_single_option_of_group_is_fine():
    cli = make_cli()
    result = CliRunner().invoke(cli, ["--yaml", "-v"])
    assert result.exit_code == 0
    assert cli.calls == [(False, True, False, True)]


def test_no_option_of_group_is_fine():
    cli = make_cli()
    result = CliRunner().invoke(cli, ["-v"])
    assert result.exit_code == 0


def test_same_option_repeated_is_not_a_conflict():
    cli = make_cli()
    result = CliRunner().invoke(cli, ["--json", "--json"])
    assert result.exit_code == 0


def test_options_in_different_groups_do_not_conflict():
    @click.command()
    @click.option("--a", is_flag=True, exclusive_group="one")
    @click.option("--b", is_flag=True, exclusive_group="two")
    def cli(a, b):
        click.echo(f"{a} {b}")

    result = CliRunner().invoke(cli, ["--a", "--b"])
    assert result.exit_code == 0
    assert result.output.strip() == "True True"


def test_ungrouped_option_never_conflicts_with_grouped_one():
    @click.command()
    @click.option("--a", is_flag=True, exclusive_group="one")
    @click.option("--free", is_flag=True)
    def cli(a, free):
        click.echo("ok")

    assert CliRunner().invoke(cli, ["--a", "--free"]).exit_code == 0


def test_value_options_conflict_too():
    @click.command()
    @click.option("--file", "-f", exclusive_group="src")
    @click.option("--url", "-u", exclusive_group="src")
    def cli(file, url):
        click.echo("ok")

    # decorators are applied bottom-up but declaration order is top-down
    result = CliRunner().invoke(cli, ["-u", "http://x", "-f", "a.txt"])
    assert result.exit_code == 2
    assert "Options '--file' and '--url' are mutually exclusive." in result.output


def test_error_uses_first_declared_name_of_each_option():
    @click.command()
    @click.option("-f", "--file", "file_", exclusive_group="src")
    @click.option("-u", "--url", "url", exclusive_group="src")
    def cli(file_, url):
        click.echo("ok")

    result = CliRunner().invoke(cli, ["--url", "x", "--file", "y"])
    assert result.exit_code == 2
    assert "Options '-f' and '-u' are mutually exclusive." in result.output


def test_environment_variables_do_not_count():
    @click.command()
    @click.option("--json", is_flag=True, exclusive_group="fmt", envvar="USE_JSON")
    @click.option("--yaml", is_flag=True, exclusive_group="fmt")
    def cli(json, yaml):
        click.echo(f"{json} {yaml}")

    result = CliRunner().invoke(cli, ["--yaml"], env={"USE_JSON": "1"})
    assert result.exit_code == 0
    assert result.output.strip() == "True True"


def test_defaults_do_not_count():
    @click.command()
    @click.option("--level", default="info", exclusive_group="lvl")
    @click.option("--quiet", is_flag=True, exclusive_group="lvl")
    def cli(level, quiet):
        click.echo(f"{level} {quiet}")

    result = CliRunner().invoke(cli, ["--quiet"])
    assert result.exit_code == 0


def test_default_map_does_not_count():
    @click.command()
    @click.option("--a", is_flag=True, exclusive_group="g")
    @click.option("--b", is_flag=True, exclusive_group="g")
    def cli(a, b):
        click.echo("ok")

    result = CliRunner().invoke(cli, ["--a"], default_map={"b": True})
    assert result.exit_code == 0


@pytest.mark.parametrize("bad", ["", 5, ["g"], b"g"])
def test_invalid_group_value_raises_type_error(bad):
    click.Option(["--x"], exclusive_group="valid")  # a valid value is accepted
    with pytest.raises(TypeError):
        click.Option(["--x"], exclusive_group=bad)


def test_groups_are_scoped_to_one_command():
    @click.group()
    @click.option("--fast", is_flag=True, exclusive_group="mode")
    def cli(fast):
        pass

    @cli.command()
    @click.option("--slow", is_flag=True, exclusive_group="mode")
    def run(slow):
        click.echo("ran")

    result = CliRunner().invoke(cli, ["--fast", "run", "--slow"])
    assert result.exit_code == 0
    assert "ran" in result.output


def test_conflict_inside_subcommand():
    @click.group()
    def cli():
        pass

    @cli.command()
    @click.option("--a", is_flag=True, exclusive_group="g")
    @click.option("--b", is_flag=True, exclusive_group="g")
    def run(a, b):
        click.echo("ran")

    result = CliRunner().invoke(cli, ["run", "--a", "--b"])
    assert result.exit_code == 2
    assert "Options '--a' and '--b' are mutually exclusive." in result.output


def test_boolean_flag_pair_uses_first_declared_name():
    @click.command()
    @click.option("--color/--no-color", default=None, exclusive_group="paint")
    @click.option("--mono", is_flag=True, exclusive_group="paint")
    def cli(color, mono):
        click.echo("ok")

    result = CliRunner().invoke(cli, ["--mono", "--no-color"])
    assert result.exit_code == 2
    assert "Options '--color' and '--mono' are mutually exclusive." in result.output


def test_resilient_parsing_never_raises():
    cli = make_cli()
    ctx = cli.make_context("cli", ["--json", "--yaml"], resilient_parsing=True)
    assert ctx.params["use_json"] is True
    assert ctx.params["use_yaml"] is True


def test_help_still_works_with_grouped_options():
    cli = make_cli()
    result = CliRunner().invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "--json" in result.output and "--yaml" in result.output


def test_two_ungrouped_options_never_conflict():
    @click.command()
    @click.option("--a", is_flag=True, exclusive_group="one")
    @click.option("--x", is_flag=True)
    @click.option("--y", is_flag=True)
    def cli(a, x, y):
        click.echo(f"{x} {y}")

    result = CliRunner().invoke(cli, ["--x", "--y"])
    assert result.exit_code == 0
    assert result.output.strip() == "True True"

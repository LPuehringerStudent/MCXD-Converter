// Opens a worksheet in Mathcad Prime through the automation API, recalculates it,
// saves a copy and closes it. Prints one JSON line:
//   {"loaded":bool,"saved":bool,"error":string|null,"stage":string}
using System;
using System.IO;
using System.Reflection;
using System.Text.Json;
using Ptc.MathcadPrime.Automation;

static class Program
{
    static int Main(string[] args)
    {
        if (args.Length != 2)
        {
            Console.Error.WriteLine("usage: PrimeCheck <in.mcdx> <out.mcdx>");
            return 2;
        }
        // The automation assembly lives in Prime's install dir, not next to us.
        string primeDir = Environment.GetEnvironmentVariable("MCDX_PRIME_DIR")
            ?? @"C:\Program Files\PTC\Mathcad Prime 12.0.0.1";
        AppDomain.CurrentDomain.AssemblyResolve += (_, e) =>
        {
            var p = Path.Combine(primeDir, new AssemblyName(e.Name).Name + ".dll");
            return File.Exists(p) ? Assembly.LoadFrom(p) : null;
        };
        return Run(Path.GetFullPath(args[0]), Path.GetFullPath(args[1]));
    }

    static int Run(string input, string output)
    {
        string stage = "connect";
        bool loaded = false, saved = false;
        string? error = null;
        try
        {
            var app = new ApplicationCreator();
            stage = "open";
            var ws = app.Open(input);
            if (ws == null)
                throw new InvalidDataException("Prime could not open the file (Open returned null)");
            loaded = true;
            stage = "synchronize";
            ws.Synchronize();
            stage = "save";
            ws.SaveAs(output);
            saved = File.Exists(output);
            stage = "close";
            ((IMathcadPrimeWorksheet2)ws).Close(SaveOption.spDiscardChanges);
            stage = "done";
        }
        catch (Exception ex)
        {
            error = $"{ex.GetType().Name}: {ex.Message}";
        }
        Console.WriteLine(JsonSerializer.Serialize(new { loaded, saved, error, stage }));
        return error == null ? 0 : 1;
    }
}

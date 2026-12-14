// Opens a worksheet in Mathcad Prime through the automation API, recalculates it,
// saves a copy and closes it. Prints one JSON line:
//   {"loaded":bool,"saved":bool,"error":string|null,"stage":string,"pending":int,"waitedMs":int}
// Synchronize() only starts the recalculation (calling it again restarts it), so
// the copy is saved repeatedly until its result.xml has no "Pending" results left
// or MCDX_CALC_TIMEOUT_MS (default 60000) runs out; "pending" says how many were
// still open in the copy that was kept.
using System;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Xml.Linq;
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
        int pending = 0, waitedMs = 0;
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
            int timeoutMs = int.TryParse(Environment.GetEnvironmentVariable("MCDX_CALC_TIMEOUT_MS"), out var t) ? t : 60000;
            var clock = System.Diagnostics.Stopwatch.StartNew();
            int delay = 100;
            while (true)
            {
                ws.SaveAs(output);
                saved = File.Exists(output);
                pending = saved ? PendingResults(output) : 0;
                if (pending == 0 || clock.ElapsedMilliseconds + delay > timeoutMs)
                    break;
                System.Threading.Thread.Sleep(delay);
                delay = Math.Min(delay * 2, 2000);
            }
            waitedMs = (int)clock.ElapsedMilliseconds;
            stage = "close";
            ((IMathcadPrimeWorksheet2)ws).Close(SaveOption.spDiscardChanges);
            stage = "done";
        }
        catch (Exception ex)
        {
            error = $"{ex.GetType().Name}: {ex.Message}";
        }
        Console.WriteLine(JsonSerializer.Serialize(new { loaded, saved, error, stage, pending, waitedMs }));
        return error == null ? 0 : 1;
    }

    // Number of results Prime had not calculated yet when it saved the file.
    static int PendingResults(string mcdx)
    {
        // Prime keeps the file it saved open, so share access with it.
        using var file = new FileStream(mcdx, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
        using var zip = new ZipArchive(file, ZipArchiveMode.Read);
        var entry = zip.GetEntry("mathcad/result.xml");
        if (entry == null)
            return 0;
        using var stream = entry.Open();
        return XDocument.Load(stream).Root!.Elements()
            .Count(e => (string?)e.Attribute("calculation-status") == "Pending");
    }
}

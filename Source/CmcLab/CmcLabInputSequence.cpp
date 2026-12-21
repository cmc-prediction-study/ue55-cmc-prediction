#include "CmcLabInputSequence.h"
#include "Misc/FileHelper.h"

namespace
{
	const TCHAR* const Header = TEXT("t_s,move_fwd,move_right,yaw_deg");
}

bool FCmcInputSequence::Load(const FString& Path, FString& OutError)
{
	Samples.Reset();
	TArray<FString> Lines;
	if (!FFileHelper::LoadFileToStringArray(Lines, *Path))
	{
		OutError = FString::Printf(TEXT("cannot read %s"), *Path);
		return false;
	}
	bool bHeaderSeen = false;
	for (int32 LineIndex = 0; LineIndex < Lines.Num(); ++LineIndex)
	{
		const FString& Line = Lines[LineIndex];
		if (Line.IsEmpty() || Line.StartsWith(TEXT("#")))
		{
			continue;
		}
		if (!bHeaderSeen)
		{
			if (Line != Header)
			{
				OutError = FString::Printf(TEXT("%s: expected header %s"), *Path, Header);
				return false;
			}
			bHeaderSeen = true;
			continue;
		}
		TArray<FString> Cells;
		Line.ParseIntoArray(Cells, TEXT(","), /*CullEmpty=*/false);
		FCmcInputSample Sample;
		if (Cells.Num() != 4 || !LexTryParseString(Sample.TimeS, *Cells[0]) || !LexTryParseString(Sample.MoveFwd, *Cells[1])
			|| !LexTryParseString(Sample.MoveRight, *Cells[2]) || !LexTryParseString(Sample.YawDeg, *Cells[3]))
		{
			OutError = FString::Printf(TEXT("%s:%d: bad row"), *Path, LineIndex + 1);
			return false;
		}
		const bool bFirst = Samples.IsEmpty();
		if ((bFirst && Sample.TimeS != 0.0) || (!bFirst && Sample.TimeS <= Samples.Last().TimeS)
			|| FMath::Abs(Sample.MoveFwd) > 1.f || FMath::Abs(Sample.MoveRight) > 1.f)
		{
			OutError = FString::Printf(TEXT("%s:%d: t must start at 0 and increase, inputs must be in -1..1"), *Path, LineIndex + 1);
			return false;
		}
		Samples.Add(Sample);
	}
	if (Samples.IsEmpty())
	{
		OutError = FString::Printf(TEXT("%s: no rows"), *Path);
		return false;
	}
	return true;
}

bool FCmcInputSequence::Save(const FString& Path, const FString& RunId) const
{
	FString Text = FString::Printf(TEXT("# cmclab_input v1\n# pattern=record\n# seed=\n# params={\"run_id\":\"%s\"}\n%s\n"), *RunId, Header);
	for (const FCmcInputSample& Sample : Samples)
	{
		Text.Appendf(TEXT("%.6f,%.6f,%.6f,%.6f\n"), Sample.TimeS, Sample.MoveFwd, Sample.MoveRight, Sample.YawDeg);
	}
	return FFileHelper::SaveStringToFile(Text, *Path, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM);
}

int32 FCmcInputSequence::Advance(int32 Cursor, double TimeS) const
{
	while (Cursor + 1 < Samples.Num() && Samples[Cursor + 1].TimeS <= TimeS)
	{
		++Cursor;
	}
	return Cursor;
}

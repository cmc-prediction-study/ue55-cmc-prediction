#pragma once

#include "CoreMinimal.h"
#include "Misc/FileHelper.h"

/** 모든 행 공통 열. role은 표가 파일 쓸 때 채운다. */
struct FCmcRowHead
{
	double QpcS = 0.0;
	double WorldS = 0.0;
	uint64 Frame = 0;
};

namespace CmcLabCsv
{
	inline void AppendCell(FString& Out, double V) { Out.Appendf(TEXT("%.7f"), V); }
	inline void AppendCell(FString& Out, float V) { Out.Appendf(TEXT("%.9g"), V); }
	inline void AppendCell(FString& Out, int32 V) { Out.Appendf(TEXT("%d"), V); }
	inline void AppendCell(FString& Out, uint64 V) { Out.Appendf(TEXT("%llu"), V); }
	inline void AppendCell(FString& Out, bool V) { Out.AppendChar(V ? TEXT('1') : TEXT('0')); }
	inline void AppendCell(FString& Out, const TCHAR* V)
	{
		Out.AppendChar(TEXT('"'));
		Out.Append(FString(V).Replace(TEXT("\""), TEXT("\"\"")));
		Out.AppendChar(TEXT('"'));
	}
	inline void AppendCell(FString& Out, const FString& V) { AppendCell(Out, *V); }

	struct FHeaderVisitor
	{
		FString& Out;
		template <typename T> void operator()(const TCHAR* Name, const T&) { Out.AppendChar(TEXT(',')); Out.Append(Name); }
	};

	struct FValueVisitor
	{
		FString& Out;
		template <typename T> void operator()(const TCHAR*, const T& V) { Out.AppendChar(TEXT(',')); AppendCell(Out, V); }
	};
}

class FCmcTableBase
{
public:
	explicit FCmcTableBase(const TCHAR* InName) : Name(InName) {}
	virtual ~FCmcTableBase() = default;

	virtual int32 NumRows() const = 0;
	virtual bool SaveCsv(const FString& Path, const TCHAR* Role) const = 0;

	FString Name;
	bool bGrew = false;
};

/** RowT는 template <typename V> void Visit(V&& Cell) const로 "열 이름, 값"을 차례로 넘긴다. */
template <typename RowT>
class TCmcTable final : public FCmcTableBase
{
public:
	TCmcTable(const TCHAR* InName, int32 ReserveRows) : FCmcTableBase(InName) { Rows.Reserve(ReserveRows); }

	void Add(const FCmcRowHead& Head, const RowT& Row)
	{
		bGrew |= Rows.Num() == Rows.Max();
		Rows.Add(FStored{Head, Row});
	}

	virtual int32 NumRows() const override { return Rows.Num(); }

	virtual bool SaveCsv(const FString& Path, const TCHAR* Role) const override
	{
		FString Out;
		Out.Reserve((Rows.Num() + 1) * 128);
		Out.Append(TEXT("qpc_s,world_s,frame,role"));
		RowT().Visit(CmcLabCsv::FHeaderVisitor{Out});
		Out.AppendChar(TEXT('\n'));
		for (const FStored& Stored : Rows)
		{
			Out.Appendf(TEXT("%.7f,%.6f,%llu,%s"), Stored.Head.QpcS, Stored.Head.WorldS, Stored.Head.Frame, Role);
			Stored.Row.Visit(CmcLabCsv::FValueVisitor{Out});
			Out.AppendChar(TEXT('\n'));
		}
		return FFileHelper::SaveStringToFile(Out, *Path, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM);
	}

private:
	struct FStored
	{
		FCmcRowHead Head;
		RowT Row;
	};

	TArray<FStored> Rows;
};

package cn.iocoder.yudao.module.mdm.convert.member;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.member.MemberDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface MemberConvert {

    MemberConvert INSTANCE = Mappers.getMapper(MemberConvert.class);

    MemberDO convert(MemberSaveReqVO bean);

    MemberRespVO convert(MemberDO bean);

    List<MemberRespVO> convertList(List<MemberDO> list);

    PageResult<MemberRespVO> convertPage(PageResult<MemberDO> page);

    MemberSimpleRespVO convertSimple(MemberDO bean);

    List<MemberSimpleRespVO> convertSimpleList(List<MemberDO> list);

}
